# Design

## Context

本 Change（路线图 `1.7`）构建于 `1.6 add-chat-completions-proxy` 建立的非流式对话代理管道之上，在 `POST /v1/chat/completions` 中补齐 `stream: true` 的 OpenAI 兼容 SSE 流式透传能力。业务动机与范围边界见 [proposal.md](./proposal.md)，对外可观察行为契约见 [specs/prompt-tool-adapter/spec.md](./specs/prompt-tool-adapter/spec.md)。

必须遵守的核心工程约束（来自 `AGENTS.md` 与 `openspec/roadmap.md` 共享设计约定）：
- **分层依赖**：严格遵循 `api → pipeline → modules/*/service → modules/*/repository → core`，路由层不写业务逻辑，跨模块不直接访问内部实现。
- **全异步与零缓冲**：SSE 流式请求 MUST 逐块低延迟转发、不聚合完整输出文本；客户端断连时 MUST 立即 `aclose()` 上游 `httpx` 流，释放连接池槽位并中止上游 GPU 推理。
- **热路径开销**：保持零数据库查询（复用 1.2 模型快照与 1.5 Key 缓存），`gateway_overhead_ms` 目标 P99 < 30 ms。
- **扩展预留**：在流结束时向后续 `1.8`（TPM 限流记账）与 Phase 2（Billing `usage_ledger` / Observability `ttft_ms`、`tpot_ms`）提供低耦合的流式摘要回调钩子。

## Goals / Non-Goals

**Goals:**
- 在 `pipeline/chat.py` 新增 `stream_complete()` 流式编排路径，复用 `1.6` 的鉴权上下文、显式模型解析、白名单与可用性校验，并增加 `capabilities.streaming` 能力校验。
- 扩展 `modules/adapters/` 支持流式请求改写（自动注入 `stream_options.include_usage = true`）、逐帧 SSE 解析与 `model` 字段规范化、末端 `usage` 提取及缺失时的启发式 Token 估算。
- 实现建连前上游错误精确映射（HTTP `400`/`502`/`504`）与建连后流中上游异常安全收尾（SSE 错误帧 + 释放连接）。
- 确保客户端断连、请求取消或异常退出时无条件调用上游 `response.aclose()`。

**Non-Goals:**
- 不实现 RPM/TPM 限流扣减逻辑（留待 `1.8` 注册流完成回调）。
- 不实现 Qwen 专属 Prompt/Tools 适配或 `response_format` 校验（留待 `1.9`/`1.10` 在 `modules/adapters/` 内扩展）。
- 不实现智能路由、多模型 Fallback、计费落账与 Trace/Metrics 持久化（留待 Phase 2）。
- 不实现流式内容安全审核与 PII 还原（留待 Phase 3）。

## Architecture & Code Placement

### 目录与文件落位（`src/maas_gateway/`）

```text
src/maas_gateway/
├── core/
│   ├── config.py                        # 修改：新增 MAAS_UPSTREAM_STREAM_READ_TIMEOUT（流式分块读超时，默认 120.0s）
│   └── errors.py                        # 修改：确认/补充 StreamingNotSupportedError（400 streaming_not_supported）及 to_openai_error_payload() 辅助方法
├── api/
│   └── v1/
│       └── chat.py                      # 修改：根据 body.stream 分流；stream=True 时调用 pipeline.stream_complete() 并返回 StreamingResponse
├── pipeline/
│   └── chat.py                          # 修改：抽取模型解析/校验公共方法；新增 stream_complete() 与 ChatStreamResult（含流式结束摘要钩子）
└── modules/
    └── adapters/
        ├── schemas.py                   # 修改：ChatCompletionRequest 补充 stream_options 字段类型；新增 StreamUsageSummary DTO
        ├── base.py                      # 修改：ChatAdapter Protocol 扩展 normalize_stream_chunk() 方法
        ├── openai_compat.py             # 修改：build_request() 在 stream=True 时注入 stream_options.include_usage=True；实现 normalize_stream_chunk()
        └── streaming.py                 # 新增：零缓冲 SSE 帧解析器（iter_sse_frames）、SSE 帧编码与轻量字符启发式 Token 估算器
```

同步更新 `.env.example`，增加 `MAAS_UPSTREAM_STREAM_READ_TIMEOUT=120.0` 示例项。

### 分层调用链路

```text
POST /v1/chat/completions (api/v1/chat.py)
  ├─ Depends(authenticate_virtual_key)          # 1.5 AuthContext（内存 TTL 缓存）
  ├─ body.stream == False → pipeline.complete() # 1.6 既有非流式路径（行为不变）
  └─ body.stream == True  → pipeline.stream_complete(request, auth_ctx, is_disconnected=http_request.is_disconnected)
       ├─ 1. 模型存在性(404) → 授权(403) → 可用性(503)           # 复用 1.6 校验逻辑
       ├─ 2. 流式能力校验：capabilities.streaming is False → 400 streaming_not_supported
       ├─ 3. AdapterService.get_adapter(provider)               # 未注册 → 502 upstream_error
       ├─ 4. resolve_secret_ref(api_key_ref)                    # 运行时解析上游密钥
       ├─ 5. adapter.build_request(...)                         # 注入 stream_options.include_usage=True，映射 upstream_model
       ├─ 6. httpx.AsyncClient.send(req, stream=True)           # 建连握手（先于 StreamingResponse）
       │      ├─ TimeoutException → 504 upstream_timeout
       │      ├─ HTTPError        → 502 upstream_error
       │      └─ status >= 400    → aread() + aclose() → 复用 1.6 映射为 502/400
       └─ 7. 返回 ChatStreamResult(stream=async_gen, headers={Content-Type/Cache-Control/X-Accel-Buffering/X-Maas-*})
              └─ async_gen 逐帧运行：
                   ├─ 检查 is_disconnected() → 中止并进入 finally
                   ├─ iter_sse_frames(upstream_resp.aiter_lines()) 零缓冲逐帧产出
                   ├─ data == "[DONE]" → 透传 "data: [DONE]\n\n" 并结束循环
                   ├─ adapter.normalize_stream_chunk() → 规范化 model，提取 usage / 累加输出字符数
                   ├─ 异常捕获（TimeoutException / HTTPError）→ 记日志 + 输出 SSE 错误事件帧
                   └─ finally：无条件 await upstream_resp.aclose() + 生成 StreamUsageSummary（缺失时估算并置 is_estimated=True）+ 触发可选完成回调
```

### 数据库 Schema 与迁移

本 Change **不涉及任何数据库表新增或字段变更**，无需新建 Alembic 迁移脚本。

## Decisions

### Decision 1: 先完成上游建连握手，再构造 `StreamingResponse`
- **决策**：在 `pipeline.stream_complete()` 内使用 `client.build_request(...)` 配合 `await client.send(req, stream=True)` 等待上游返回 HTTP 响应头；若上游建连超时、网络报错或返回非 `2xx` 状态码，立即读取错误摘要、关闭上游响应并抛出对应 `MaasError`，由全局异常处理器返回标准 HTTP `400`/`502`/`504` OpenAI JSON 响应；仅在上游返回 `2xx` 后才向路由层返回 `ChatStreamResult` 并构建 `StreamingResponse`。
- **理由**：一旦 `StreamingResponse` 开始响应，HTTP `200 OK` 状态码与响应头即已提交给客户端，无法再改写为 `502`/`504`/`400`。提前完成建连握手可确保流建立前的故障与 `1.6` 非流式错误契约完全一致。
- **备选方案**：在 `StreamingResponse` 生成器内部发起 `async with client.stream(...)`。放弃原因：上游不可达或 500 时客户端会收到 HTTP `200 OK`，破坏 OpenAI SDK 的错误重试与异常处理逻辑。

### Decision 2: 基于 `aiter_lines()` 的逐事件零缓冲转发
- **决策**：在 `modules/adapters/streaming.py` 中基于 `upstream_resp.aiter_lines()` 实现 `iter_sse_frames()`，每遇到 SSE 事件分隔空行即立刻将当前事件交由 `adapter.normalize_stream_chunk()` 处理并 `yield` 给客户端；同时响应头固定设置 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`。
- **理由**：`aiter_lines()` 按行流式产出，无需等待整个响应体；以 SSE 事件为单位解析既能保证单个 `data: {...}` 跨 TCP 分包时 JSON 完整（从而准确替换 `model` 字段并提取 `usage`），又满足零跨帧缓冲、首 Token 立即下发的要求。
- **备选方案**：直接透传 `aiter_raw()` 原始字节块。放弃原因：无法可靠重写跨分包的 `model` 字段，也无法无损提取末端 `usage` 对象。

### Decision 3: 双重断连检测与 `finally` 无条件 `aclose()`
- **决策**：在流式生成器内结合两种取消机制：（1）捕获 `asyncio.CancelledError` 与 `GeneratorExit`；（2）在逐帧迭代前检查 FastAPI `await request.is_disconnected()`。无论正常结束、客户端断连还是上游异常，均在 `finally` 块中无条件执行 `await upstream_resp.aclose()` 并记录结构化日志（绑定 `trace_id`、`tenant_id`、`key_id`、`model_id`，严禁含密钥）。
- **理由**：不同 ASGI 服务器（如 Uvicorn + HTTP/1.1 vs HTTP/2）在客户端关闭套接字时触发取消的时机不同，双重机制可确保上游 vLLM TCP 连接被第一时间关闭，防止 GPU 继续解码浪费算力（PRD §6.2）。
- **备选方案**：仅依赖 Python 异步生成器垃圾回收关闭上游响应。放弃原因：GC 时机不可控，高并发下会迅速耗尽上游连接池与 GPU 并发槽位。

### Decision 4: 流传输中上游异常的 SSE 安全收尾
- **决策**：当 HTTP `200 OK` 响应头已发送后，若上游读取阶段抛出 `httpx.TimeoutException` 或 `httpx.HTTPError`，网关立即捕获异常、在 `finally` 中关闭上游流、记录包含 `trace_id` 的错误日志，并向客户端发送一条标准 OpenAI 错误结构的 SSE 帧：`data: {"error":{"message":"...","type":"api_error","param":null,"code":"upstream_timeout"|"upstream_error"}}\n\n` 后正常结束生成器。
- **理由**：避免未捕获异常导致 ASGI 连接异常重置或客户端无限挂起，同时向调用方明确传递可解析的错误码与 `trace_id`。
- **备选方案**：流中异常直接吞掉并静默结束流。放弃原因：客户端无法区分正常生成完成与上游半途崩溃，易将截断文本误判为完整回答。

### Decision 5: `stream_options.include_usage` 注入与轻量启发式缺失估算
- **决策**：`OpenAICompatibleAdapter.build_request()` 在 `request.stream` 为 `True` 时强制设置 `stream_options["include_usage"] = True`（合并保留客户端传入的其他 `stream_options` 键值）。在流式转发过程中若解析到非空 `usage` 对象，直接记录精确值（`is_estimated=False`）；若流结束时未收到 `usage`（旧版引擎或中途断连），使用 `streaming.py` 中的轻量字符启发式估算函数基于输入消息文本长度与累计输出字符数计算 `prompt_tokens` / `completion_tokens` 并置 `is_estimated=True`，封装为 `StreamUsageSummary` 交付给 `ChatPipeline` 可选的完成回调钩子。
- **理由**：不引入 `tiktoken` 等重型依赖或同步 CPU 阻塞，零热路径延迟开销，且满足 `AGENTS.md` §6 对「`usage` 缺失时估算」的测试要求与 Phase 2 `BIL-02` 的无缝衔接。
- **备选方案**：在 Phase 1 引入 `tiktoken` 并在流结束后用 `asyncio.to_thread` 计算。放弃原因：Phase 1 尚未落库计费，过早引入词表下载与依赖增加部署复杂度；Phase 2 `2.4` 可在估算器接口后平滑升级。

## Hot-Path Performance & Caching

- **零数据库查询**：流式请求与 `1.6` 共享同一套热路径缓存——`AuthContext` 命中 `1.5` 内存 TTL 缓存，`ModelSpec` 命中 `1.2` 进程内只读快照字典（`O(1)`）。
- **O(1) 内存占用**：流式透传过程不缓存完整生成文本，仅持有当前单个 SSE 事件缓冲及累计输出字符计数器（整数），高并发长文本输出下内存占用恒定。
- **极低逐帧附加开销**：每帧仅执行轻量 JSON 解析/序列化（典型 chunk 100–500 字节，耗时 `< 0.05 ms`），建连前网关预处理耗时仍预计 `< 3 ms`，远低于 `gateway_overhead_ms` P99 < 30 ms 的 NFR 指标。
- **连接池保护**：复用全局 `httpx.AsyncClient` 连接池，并为流式场景单独提供 `MAAS_UPSTREAM_STREAM_READ_TIMEOUT`（默认 `120.0s`，控制相邻 chunk 间最大空闲等待），防止慢推理误触发非流式 60s 读超时，同时防止僵尸上游永久占满连接池。

## Assumptions

1. **依赖前置假设**：`1.6 add-chat-completions-proxy` 已按其 `design.md` 就绪，包括 `ChatPipeline`、`ChatAdapter`、`OpenAICompatibleAdapter`、`httpx.AsyncClient` 全局连接池与统一错误映射辅助函数。
2. **流中错误 SSE 帧约定**：HTTP `200 OK` 响应头发出后发生上游异常时，发送单条 `data: {"error": ...}\n\n` SSE 事件后正常关闭流。
3. **能力矩阵默认值**：当注册表模型 `capabilities` 字典未显式声明 `streaming` 键时默认视为 `True`，仅当显式配置 `streaming: false` 时拒绝并返回 `400 streaming_not_supported`。
4. **Phase 1 估算器定位**：缺失 `usage` 时的字符启发式估算仅产出内存态 `StreamUsageSummary`（含 `is_estimated=True`）供日志与后续钩子使用，不持久化到数据库（落账由 Phase 2 `2.4` 负责）。
5. **流式读超时语义**：`MAAS_UPSTREAM_STREAM_READ_TIMEOUT`（默认 `120.0s`）作为单个流式请求的读超时传入 `httpx.Timeout`，覆盖连接建立后单次读取等待时间。

## Risks / Trade-offs

- **[上游反向代理/网关默认开启响应缓冲导致首 Token 延迟劣化]** → 在所有 SSE 响应中固定输出 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`，并在部署文档中说明 Nginx 禁用 `proxy_buffering`。
- **[部分第三方 OpenAI 兼容上游不识别 `stream_options` 或返回非标准 SSE 注释行]** → `iter_sse_frames()` 自动忽略以 `:` 开头的 SSE 心跳注释行；对无法解析为 JSON 且非 `[DONE]` 的 `data:` 行采用告警日志 + 原样透传策略，避免中断正常对话；后续如需按模型关闭 `include_usage` 注入，可在 `ModelSpec` 或 Adapter 层通过配置开关扩展。
- **[高并发长流式连接耗尽全局 `httpx` 连接池]** → 通过 `MAAS_UPSTREAM_MAX_CONNECTIONS`（默认 200）与 `MAAS_UPSTREAM_STREAM_READ_TIMEOUT`（默认 120s）保护，配合 `finally` 强制 `aclose()` 避免泄漏。
- **[客户端在 `StreamingResponse` 创建前、上游已建连后瞬间断连]** → 在 `api/v1/chat.py` 返回 `StreamingResponse` 时的异常保护块内确保若响应未能交付则立即 `aclose()` 上游句柄。
