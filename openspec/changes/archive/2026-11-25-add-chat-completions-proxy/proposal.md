# Proposal: 业务开发者可以用虚拟 Key 以 OpenAI 格式调用指定模型完成非流式对话，从而零改造接入私有 vLLM 模型

## Why

目前网关已完成基础设施启动（1.1）、模型注册表配置同步与热更新（1.2/1.3）、虚拟 Key 签发吊销（1.4）以及数据面鉴权与模型列表查询（1.5），但尚未提供核心的数据面推理代理接口。**业务开发者**需要能够直接使用现有 OpenAI SDK 或标准 HTTP 客户端，携带网关签发的虚拟 Key 调用指定纳管模型完成非流式对话，**从而**以零代码改造成本安全接入私有 vLLM 节点及外部 OpenAI 兼容云模型，同时确保未授权或不可用模型在网关侧被拦截，不浪费上游 GPU 算力。

- **关联 PRD 需求**：`ADP-01`（可插拔 Adapter 架构与 `OpenAICompatibleAdapter`）、`GW-03` 验收场景（虚拟 Key 模型权限校验与越权拦截）、`PRD §5.1`（`POST /v1/chat/completions` 与标准 `X-Maas-*` 返回头）
- **所属阶段**：Phase 1（最小闭环网关 MVP，路线图编号 1.6，依赖 1.5）

## What Changes

- 新增数据面接口 `POST /v1/chat/completions`（非流式 OpenAI 兼容对话补全），复用 1.5 的虚拟 Key 认证上下文。
- 在网关对话请求路径中实现显式 `model` 解析、虚拟 Key `allowed_models` 模型授权校验与模型可用状态检查：未注册模型返回 `404`（`model_not_found`），未授权模型返回 `403`（`model_not_allowed`），`disabled` 模型返回 `503`（`model_unavailable`），均不触发上游调用。
- 建立可插拔的 Prompt & Tool Adapter 抽象协议与注册表，实现首批 `OpenAICompatibleAdapter`（覆盖 `vllm`、`sglang`、`openai`、`deepseek` 等 OpenAI 兼容上游），预留 `AnthropicAdapter` 扩展位。
- 建立对话请求编排管道（`pipeline/chat.py`）与 lifespan 托管的全局异步上游 HTTP 连接池，完成上游密钥引用解析、请求转发、响应规范化及错误映射（上游 5xx/连接失败 → `502 upstream_error`，上游超时 → `504 upstream_timeout`）。
- 为成功的对话补全响应注入标准网关响应头：`X-Maas-Model-Used`、`X-Maas-Route-Reason`（显式模式 JSON）与 `X-Maas-Fallback-Used: false`（连同 1.1 中间件注入的 `X-Maas-Trace-Id`）。

## Capabilities

### New Capabilities
- `prompt-tool-adapter`: 可插拔模型协议适配能力、OpenAI 兼容上游非流式对话转发、响应规范化与上游异常映射。
- `api-gateway`: 数据面 `POST /v1/chat/completions` 入口、虚拟 Key 模型白名单越权拦截（`403 model_not_allowed`）、模型注册与可用性校验及标准 `X-Maas-*` 响应头输出。

### Modified Capabilities
<!-- 当前 openspec/specs/ 为空，无已归档 Capability 需修改 -->

## Out of Scope

本 Change 严格聚焦于「非流式显式模型对话代理」最小闭环，以下内容明确不做：
- **SSE 流式对话代理**（`stream=true`）：由后续 Change 1.7（`add-sse-streaming-proxy`）实现；本 Change 中收到 `stream=true` 将返回明确参数错误。
- **RPM/TPM 限流**：由 Change 1.8（`add-key-rate-limiting`）实现。
- **Qwen 专属 Prompt 适配与 Tool Calling 适配**（`developer` role 转换、`tools`/`tool_calls` 校验与降级）：由 Change 1.9（`add-prompt-tool-adaptation`）实现。
- **Structured Outputs 适配**（`response_format` 的 `json_object`/`json_schema` 透传与校验）：由 Change 1.10（`add-structured-output-adaptation`）实现。
- **后台健康探测与自动熔断**：由 Change 1.11（`add-model-health-check`）实现。
- **智能策略路由与自动 Fallback**（`model="auto"`、合规过滤、SLA 加权打分、上游故障自动切换）：属于 Phase 2（2.1–2.3）；本 Change 中 `model="auto"` 视为未注册模型返回 `404`。
- **Token 计量落账、预算预检（`402`）与告警、Trace 落盘与 Prometheus 指标、推理思考标签标准化**：属于 Phase 2（2.4–2.10）。
- **安全护栏（PII 脱敏、提示注入检测、内容审核、分级拒答）**：属于 Phase 3（3.1–3.4）。
- **PRD §1.3 非目标**：不自研底层推理引擎、不做前端编排画布、不做在线支付与微调/K8s 调度。

## Impact

- **对外 API 变更**：
  - 新增 `POST /v1/chat/completions`（仅非流式），兼容 OpenAI Chat Completions 请求/响应体与错误格式。
  - 成功响应新增响应头：`X-Maas-Model-Used`、`X-Maas-Route-Reason`、`X-Maas-Fallback-Used`（`X-Maas-Trace-Id` 由 1.1 中间件统一提供）。
- **数据库 Schema 变更**：无（不新增表或字段，无需 Alembic 迁移；模型元数据直接读取 1.2 建立的进程内注册表快照）。
- **新增第三方依赖**：无（复用 `pyproject.toml` 已声明的 `fastapi`、`httpx`、`pydantic`）。
- **配置变更**：在 `core/config.py` 与 `.env.example` 新增上游 HTTP 客户端超时与连接池配置项（`MAAS_UPSTREAM_CONNECT_TIMEOUT`、`MAAS_UPSTREAM_READ_TIMEOUT`、`MAAS_UPSTREAM_POOL_TIMEOUT`、`MAAS_UPSTREAM_MAX_CONNECTIONS`、`MAAS_UPSTREAM_MAX_KEEPALIVE_CONNECTIONS`）。
- **受影响代码包**：`src/maas_gateway/api/v1/`、`src/maas_gateway/pipeline/`、`src/maas_gateway/modules/adapters/`、`src/maas_gateway/core/`、`src/maas_gateway/main.py`。
