# Proposal: 业务开发者可以以 SSE 流式方式获取对话结果，从而在首个 Token 生成时即可展示给终端用户

## Why

在 `1.6 add-chat-completions-proxy` 完成非流式对话代理闭环后，业务开发者在长文本生成与交互式对话场景下仍需等待整段补全结束才能收到响应，终端用户首字等待时间过长、交互体验不佳。本 Change 面向**业务开发者**，使其可以通过标准 OpenAI `POST /v1/chat/completions`（`stream: true`）以 **SSE（Server-Sent Events）流式方式**实时获取模型输出，在首个 Token 生成时即可逐块展示给终端用户；同时在客户端中途断连时及时取消上游推理流，避免宝贵的 GPU（如 RTX 4090 vLLM）算力浪费，并自动向上游注入 `stream_options.include_usage` 为后续计费与观测提供准确的 Token 数据。

- **关联 PRD 需求**：`ADP-06`（流式透传零缓冲与 `stream_options.include_usage` 注入）、PRD §6.2 NFR「流式稳定性」（客户端断连取消上游 `httpx` 流）、PRD §5.1 数据面 API 返回头规范
- **所属阶段**：`Phase 1：最小闭环网关（MVP）`（路线图编号 `1.7`，前置依赖 `1.6 add-chat-completions-proxy`）

## What Changes

- 解除 `1.6` 中对 `stream: true` 统一返回 `400` 的临时限制，在 `POST /v1/chat/completions` 与对话编排管道中新增 `stream: true` 流式代理分支。
- 新增目标模型流式能力校验：当目标模型注册表 `capabilities.streaming` 为 `false` 时，在调用上游前直接返回 HTTP `400`（`code="streaming_not_supported"`）。
- 实现 SSE 零缓冲逐块透传：使用上游异步流逐事件（SSE frame）解析与实时转发，将每个数据块中的 `model` 字段规范化为网关 `model_id`，保持 OpenAI `data: {...}\n\n` 与终止帧 `data: [DONE]\n\n` 协议兼容，并附带 `Cache-Control: no-cache`、`X-Accel-Buffering: no` 及完整 `X-Maas-*` 响应头。
- 自动向上游 OpenAI 兼容接口注入 `stream_options: {"include_usage": true}`（尊重调用方显式传入的其他 `stream_options` 字段，且不覆盖上游对流式协议的兼容要求），同时在流式透传过程中解析末端 `usage` 块，并在上游未返回 `usage`（如旧版引擎或中途断连）时生成估算标记与本地字符启发式估算结果供后续计量/观测钩子消费。
- 实现客户端断连与取消传播：客户端关闭连接、取消请求或服务端触发关闭时，MUST 立即取消并关闭上游 `httpx` 流（`aclose()`），确保不产生连接或 GPU 推理泄漏。
- 明确流式错误处理边界：上游建立连接/收到响应头前的失败（`5xx`/超时/`400`/连接异常）按 `1.6` 统一映射为标准 OpenAI HTTP 错误响应（`502`/`504`/`400`）；流已开始后若上游异常中断，则安全关闭上游流、记录结构化错误日志（含 `trace_id`）并向客户端发送规范化的 SSE 错误事件或安全结束流，不导致进程异常或连接挂死。

## Capabilities

### New Capabilities

- `prompt-tool-adapter`: 为对话补全代理提供 OpenAI 兼容的 SSE 流式零缓冲逐块透传、`stream_options.include_usage` 自动注入、目标模型流式能力校验、客户端断连自动取消上游流，以及流式 `usage` 提取与缺失估算基础能力（覆盖 `ADP-06` 与 NFR 流式稳定性）。

### Modified Capabilities

<!-- 当前 openspec/specs/ 为空，无已归档主规范变更 -->

## Out of Scope

- **不实现 RPM/TPM 限流与流式完成后限流账本扣减**：留待 `1.8 add-key-rate-limiting` 接入管道钩子。
- **不实现 `developer` 角色转换、`tools`/`tool_calls` 适配与 `response_format` JSON Schema 适配**：留待 `1.9 add-prompt-tool-adaptation` 与 `1.10 add-structured-output-adaptation`。
- **不实现智能路由（`model="auto"`）、合规过滤与上游失败自动 Fallback**：留待 Phase 2（`2.1`–`2.3`）。
- **不实现计费流水持久化（`usage_ledger`）、预算阻断与告警 Webhook**：留待 Phase 2（`2.4`–`2.7`）；本 Change 仅在流式结束时收集 `usage` 或缺失估算摘要至内存结果回调接口，不写库。
- **不实现 `request_traces` 落盘、TTFT/TPOT 统计持久化与 Prometheus `/metrics` 指标**：留待 Phase 2（`2.8`–`2.9`）。
- **不实现流式输出 Post-call 安全审核与 PII 脱敏还原**：留待 Phase 3（`3.1`–`3.4`）。
- **遵守 PRD §1.3 非目标**：不涉及推理引擎自研、前端 UI、在线支付与模型微调/K8s 调度。

## Impact

- **对外 API 变化**：
  - `POST /v1/chat/completions`：当请求体 `stream: true` 且目标模型支持流式时，响应状态码为 HTTP `200 OK`，`Content-Type: text/event-stream; charset=utf-8`，响应头包含 `Cache-Control: no-cache`、`X-Accel-Buffering: no`、`X-Maas-Trace-Id`、`X-Maas-Model-Used`、`X-Maas-Route-Reason`、`X-Maas-Fallback-Used: false`；响应体逐块输出标准 OpenAI SSE 帧并以 `data: [DONE]\n\n` 结束。
  - 当目标模型 `capabilities.streaming` 为 `false` 时，返回 HTTP `400 Bad Request`（`error.type="invalid_request_error"`，`error.code="streaming_not_supported"`）。
  - 流建立前上游故障/超时/参数错误继续遵循 `1.6` 的 HTTP `502`（`upstream_error`）/ `504`（`upstream_timeout`）/ `400`（`upstream_bad_request`）契约。
- **数据库 Schema 变化**：无（不新增或修改任何数据表与字段，无需 Alembic 迁移）。
- **新增第三方依赖变化**：无（复用现有 `FastAPI`/`Starlette` 与 `httpx.AsyncClient` 流式能力，符合 `AGENTS.md` §3 技术栈锁定约束）。
- **受影响代码模块**：`src/maas_gateway/api/v1/chat.py`、`src/maas_gateway/pipeline/chat.py`、`src/maas_gateway/modules/adapters/`（`base.py`、`openai_compat.py`、`schemas.py`、`service.py`）、`src/maas_gateway/core/config.py`、`src/maas_gateway/core/errors.py` 及 `.env.example`。
