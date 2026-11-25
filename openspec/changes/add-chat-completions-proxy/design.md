# Design

## Context

本 Change（路线图 1.6）在已完成的应用骨架（1.1）、模型注册表只读快照（1.2/1.3）、租户与虚拟 Key 管理（1.4）及数据面鉴权依赖 `authenticate_virtual_key`（1.5）之上，构建核心数据面非流式对话补全代理闭环。动机与业务范围见 [proposal.md](./proposal.md)，外部契约见 `specs/api-gateway/spec.md` 与 `specs/prompt-tool-adapter/spec.md`。

核心工程约束（来自 `AGENTS.md` 与 `openspec/roadmap.md`）：
- 严格遵循分层依赖：`api → pipeline → modules/*/service → modules/*/repository → core`，禁止跨模块访问 ORM/repository，路由层不写业务逻辑。
- 全异步执行；全局复用 `httpx.AsyncClient` 连接池并配置显式超时；错误统一通过 `core/errors.py` 的 `MaasError` 层级输出 OpenAI 格式。
- 热路径禁止每请求查库，`gateway_overhead_ms` 目标 P99 < 30 ms。
- 必须为 1.7（SSE 流式）、1.8（限流）、1.9/1.10（Qwen/Tools/JSON Schema 适配）及 Phase 2/3（Router、Billing、Observability、Safety）预留清晰无侵入的扩展点。

## Goals / Non-Goals

**Goals:**
- 建立 `pipeline/chat.py` 对话请求编排管道，串联鉴权上下文、显式模型解析与白名单校验、协议适配、上游异步调用与响应头构造。
- 建立 `modules/adapters/` 可插拔适配器架构（`ChatAdapter` Protocol + `AdapterService` 注册表）及首个生产可用实现 `OpenAICompatibleAdapter`（覆盖 `vllm`、`sglang`、`openai`、`deepseek`）。
- 在 FastAPI `lifespan` 中统一托管全局 `httpx.AsyncClient`，实现超时控制、连接复用与安全的上游错误映射（零密钥泄露）。
- 保证 `POST /v1/chat/completions` 在单次调用中零数据库查询（完全命中 1.2 模型快照与 1.5 Key 缓存）。

**Non-Goals:**
- 不实现 SSE 流式传输（1.7 在 `pipeline/chat.py` 增加 `stream=true` 分支）。
- 不实现限流器（1.8 在管道鉴权后、调用上游前插入限流钩子）。
- 不实现 Qwen 专属 Prompt/Tools 转换或 `response_format` 校验（1.9/1.10 仅扩展 `modules/adapters/`）。
- 不实现智能路由打分/Fallback/计费落账/Trace 落盘（Phase 2）。

## Architecture & Code Placement

### 目录与文件落位（`src/maas_gateway/`）

```text
src/maas_gateway/
├── main.py                              # 修改：lifespan 创建/关闭全局 httpx.AsyncClient，装配 AdapterService 与 ChatPipeline，注册 v1 chat 路由
├── core/
│   ├── config.py                        # 修改：新增上游 HTTP 客户端超时与连接池配置（MAAS_UPSTREAM_*）
│   └── errors.py                        # 修改：补充对话代理与上游异常 MaasError 子类
├── api/
│   ├── deps.py                          # 修改：新增 get_chat_pipeline 依赖获取器（复用 1.5 的 authenticate_virtual_key）
│   └── v1/
│       └── chat.py                      # 新增：POST /v1/chat/completions 路由（仅参数校验、依赖注入、响应头组装）
├── pipeline/
│   ├── __init__.py                      # 新增
│   └── chat.py                          # 新增：ChatPipeline（编排模型解析/授权 → Adapter → 上游调用 → 响应与网关头封装）
└── modules/
    └── adapters/
        ├── __init__.py                  # 新增
        ├── schemas.py                   # 新增：OpenAI 兼容 ChatCompletionRequest/Response、UpstreamRequest 等 Pydantic DTO
        ├── base.py                      # 新增：ChatAdapter Protocol（定义 build_request / parse_response 接口）
        ├── openai_compat.py             # 新增：OpenAICompatibleAdapter（覆盖 vllm / sglang / openai / deepseek）
        └── service.py                   # 新增：AdapterService（按 provider 维护适配器注册表，模块对外唯一入口）
```

同时更新 `.env.example`，补充上游超时与连接池配置项示例。

### 分层调用链路

```text
POST /v1/chat/completions (api/v1/chat.py)
  ├─ Depends(authenticate_virtual_key)        # 1.5 提供，返回 AuthContext（命中内存 TTL 缓存）
  ├─ FastAPI/Pydantic 请求体校验               # 失败经全局处理器转 400 invalid_request_error
  └─ ChatPipeline.complete(request, auth_ctx) # pipeline/chat.py
       ├─ 1. 校验 stream 参数（True → 400 streaming_not_supported）
       ├─ 2. RegistryService.get_model(model) # 1.2 进程内只读快照（未命中 → 404 model_not_found）
       ├─ 3. 模型授权校验                      # allowed_models 校验（不通过 → 403 model_not_allowed）
       ├─ 4. 模型可用性校验                    # status == "disabled" → 503 model_unavailable
       ├─ 5. AdapterService.get_adapter(provider) # 未注册 → 502 upstream_error
       ├─ 6. core.security.resolve_secret_ref(api_key_ref) # 运行时解析上游密钥
       ├─ 7. adapter.build_request(...)       # model → upstream_model，构造 URL/Headers/Body
       ├─ 8. httpx.AsyncClient.post(...)      # 全局连接池异步调用 + 异常捕获映射（502/504/400）
       ├─ 9. adapter.parse_response(...)      # 规范化响应体（model → model_id）
       └─ 10. 封装 ChatPipelineResult（response + X-Maas-* 响应头字典）
```

### 数据库 Schema 与迁移

本 Change **不涉及任何数据库表新增或字段变更**，无需新增 Alembic 迁移脚本：
- 模型元数据通过 `RegistryService.get_model(model_id)` 读取 1.2 建立的进程内只读快照。
- 租户与虚拟 Key 权限通过 1.5 的 `AuthContext`（进程内 TTL 缓存）获取。

## Decisions

### Decision 1: 显式模型校验顺序（存在性 → 授权 → 可用性）
- **决策**：在 `ChatPipeline` 中按 `未注册 (404 model_not_found)` → `未授权 (403 model_not_allowed)` → `已禁用 (503 model_unavailable)` 的顺序校验。
- **理由**：与 `openspec/roadmap.md` 共享约定第 7 条一致；同时满足 PRD GW-03 验收场景（已注册的 `deepseek-r1` 对仅授权 `["qwen-14b"]` 的 Key 返回 `403 model_not_allowed`），并让 Phase 1 中未注册的 `model="auto"` 一致返回 `404 model_not_found`。
- **备选方案**：先校验 `allowed_models` 再查注册表。放弃原因：若 Key 配置 `allowed_models=["qwen-14b"]` 且请求 `model="auto"` 或拼写错误模型名，会返回 `403` 而非 `404`，与约定中「`auto` 在 Phase 1 视为未注册模型返回 `404`」冲突。

### Decision 2: `disabled` 与 `degraded` 模型在显式模式下的处理
- **决策**：`status == "disabled"` 拒绝并返回 `503 Service Unavailable`（`code="model_unavailable"`）；`status == "degraded"` 在 Phase 1 显式模式下仍允许尝试转发。
- **理由**：`disabled` 是管理员主动下线状态，必须阻断调用且与 `404` 语义区分；`degraded` 在 PRD REG-05 中定义为「路由层不再将其作为首选节点」，Phase 1 尚未引入 Fallback 路由，显式指定时直接尝试上游可在节点短暂抖动恢复时保持可用，失败时由上游错误映射返回 `502`/`504`。
- **备选方案**：将 `disabled` 返回 `404 model_not_found`。放弃原因：`503 model_unavailable` 更准确反映已授权模型处于维护/禁用状态，方便调用方区分配置错误与临时不可用。

### Decision 3: Adapter 抽象协议与 `AdapterService` 注册表
- **决策**：在 `modules/adapters/base.py` 定义 `ChatAdapter(Protocol)`，包含 `build_request(request, model, api_key) -> UpstreamRequest` 与 `parse_response(raw_body, model) -> ChatCompletionResponse`；`AdapterService` 维护 `dict[str, ChatAdapter]`，默认将 `vllm`、`sglang`、`openai`、`deepseek` 映射到同一个 `OpenAICompatibleAdapter` 实例（无状态、线程/协程安全），并支持按 `provider` 注册扩展（为 1.9 `QwenAdapter` 与后续 `AnthropicAdapter` 预留）。
- **理由**：符合 `AGENTS.md` §4 可插拔点使用 `Protocol` + 注册表的要求，且 1.9/1.10 可通过扩展 `modules/adapters/`（或在 `AdapterService` 中按 `provider`/模型特征解析适配器）完成，无需修改 `pipeline/chat.py`。
- **备选方案**：在 `pipeline/chat.py` 中用 `if/elif provider == ...` 分支直接拼装请求。放弃原因：违反模块边界，后续扩展 Qwen/Anthropic 时会导致管道膨胀。

### Decision 4: OpenAI 请求/响应 DTO 的前向兼容策略
- **决策**：`ChatCompletionRequest` 校验核心必填字段（`model: str` 非空、`messages: list[ChatMessage]` 至少 1 条、`stream: bool = False`），同时使用 `model_config = ConfigDict(extra="allow")` 透传标准 OpenAI 可选参数（如 `temperature`、`top_p`、`max_tokens`、`stop`、`presence_penalty`、`frequency_penalty`、`seed`、`user` 等）；`ChatCompletionResponse` 校验标准核心字段（`id`、`object`、`created`、`model`、`choices`）并允许上游附加字段（如 `usage`、`system_fingerprint`）透传。
- **理由**：业务方使用官方 OpenAI SDK 时可能携带多种可选参数，允许透传可确保「零改造接入」，同时由 Pydantic 保证基础结构与类型安全（`mypy --strict` 通过）。
- **备选方案**：严格 `extra="forbid"` 枚举全部 OpenAI 字段。放弃原因：OpenAI API 字段持续演进，过严校验会导致合法 SDK 请求误报 400。

### Decision 5: 上游 `httpx.AsyncClient` 生命周期与错误映射边界
- **决策**：在 `main.py` 的 `lifespan` 中创建单一 `httpx.AsyncClient`（挂载至 `app.state.http_client`），显式配置 `Timeout(connect=5.0, read=60.0, write=10.0, pool=5.0)` 与 `Limits(max_connections=200, max_keepalive_connections=50)`（均可通过 `MAAS_UPSTREAM_*` 覆盖），在应用关闭时 `await client.aclose()`。上游错误映射规则：
  - `httpx.TimeoutException` → `504`（`code="upstream_timeout"`）
  - `httpx.HTTPError`（连接/协议/网络错误）、上游 `5xx`、上游 `401`/`403`、响应非合法 JSON → `502`（`code="upstream_error"`）
  - 上游 `400`/`422` → `400`（`code="upstream_bad_request"`），仅提取安全摘要，禁止回显请求头或敏感信息
  - 上游 `429` → `502`（`code="upstream_error"`，Phase 2 引入 Fallback 后将触发切换，避免与网关自身 429 限流语义混淆）
- **理由**：复用 TCP/TLS 连接池显著降低热路径延迟；将上游 `401`/`403` 归口为 `502` 可彻底避免向业务方暴露上游凭证配置问题。

## Hot-Path Performance & Caching

- **零数据库查询**：热路径仅访问 `AuthContext`（1.5 内存 TTL 缓存）与 `RegistryService.get_model()`（1.2 进程内只读快照字典查找，`O(1)`）。
- **零阻塞 IO**：上游调用全异步走 `httpx.AsyncClient` 连接池，环境变量密钥解析为纯内存 `os.getenv`（封装于 `core/security.resolve_secret_ref`）。
- **预期开销**：鉴权缓存命中 + 字典查找 + Pydantic 序列化/反序列化，单请求网关附加开销预计 `< 3 ms`（远低于 `gateway_overhead_ms` P99 < 30 ms 的 NFR 目标）。

## Assumptions

1. **依赖前置假设**：Change 1.1–1.5 已按 `openspec/roadmap.md` 共享设计约定就绪，包括 `core/errors.py`（`MaasError` 及全局 OpenAI 错误处理器、FastAPI `RequestValidationError` 转 `400 invalid_request_error`）、`core/security.resolve_secret_ref()`、`RegistryService.get_model()` 及 `api/deps.py` 中的 `authenticate_virtual_key` 与 `AuthContext`。
2. **`stream=true` 暂返 400**：在 Change 1.7 落地前，收到 `stream=true` 返回 `400 invalid_request_error`（`code="streaming_not_supported"`），1.7 实施时直接替换为 SSE 流式分支。
3. **`disabled` 返回 503，`degraded` 显式放行**：已授权但 `disabled` 的模型返回 `503 model_unavailable`；`degraded` 模型在 Phase 1 无 Fallback 路由时仍允许显式尝试。
4. **`X-Maas-Route-Reason` 显式格式**：采用紧凑 JSON（`separators=(",", ":")`），格式为 `{"strategy":"explicit","selected":"<model_id>"}`，与 PRD RTR-04 结构兼容且便于 Phase 2 扩展。
5. **上游 `429` 归口为 `502`**：Phase 1 将上游 `429` 统一映射为 `502 upstream_error`，与网关自身限流（1.8 的 `429`）语义解耦，并为 Phase 2 Fallback 提供统一重试信号。

## Risks / Trade-offs

- **[上游错误响应包含敏感信息或大体积 HTML]** → 错误映射层仅记录截断后的结构化日志（绑定 `trace_id`、`tenant_id`、`key_id`、`model_id`，严禁记录 `Authorization` 头与密钥），向客户端返回固定安全英文提示或脱敏后的上游 `error.message`（限长 500 字符）。
- **[默认 60s 读取超时对长推理模型偏短]** → 通过 `MAAS_UPSTREAM_READ_TIMEOUT` 环境变量可调，并在 `.env.example` 中明确说明；1.7 引入流式模式后首 Token 延迟由流式读超时接管。
- **[全局 `RequestValidationError` 返回 422 与 OpenAI 400 习惯不一致]** → 若 1.1 尚未覆盖 FastAPI `RequestValidationError` 处理器，本 Change 需确认将请求体校验失败统一转为 HTTP `400` + OpenAI `invalid_request_error` 格式（与 `AGENTS.md` §5.5 一致）。
