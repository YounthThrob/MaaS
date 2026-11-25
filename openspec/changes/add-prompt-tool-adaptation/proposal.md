# Proposal: 业务开发者可以使用 `developer` 角色与 `tools` 调用 Qwen 模型，从而获得标准 OpenAI 格式的 `tool_calls`

## Why

- **用户故事**：作为**业务开发者**，我希望使用 OpenAI 新版 SDK 的 `developer` 角色与标准 `tools` / `tool_choice` 参数调用私有部署的 Qwen 模型（如 RTX 4090 上的 vLLM `Qwen2.5-14B-Instruct-AWQ`），从而无需为不同底层模型编写定制适配代码即可获得标准 OpenAI 格式的 `tool_calls` 响应与一致的提示词行为。
- **问题背景**：在基础非流式对话代理（1.6）打通后，业务方使用最新 OpenAI SDK 接入 Qwen2.5 等私有模型时仍面临三类协议差异：一是 Qwen/vLLM 等上游不原生识别 `developer` 角色或对多条 `system` 消息敏感；二是不同模型对 `tools` / `tool_choice` 的支持程度不一，缺乏能力前置校验与降级机制；三是上游解析器（如 Hermes parser）返回的 `tool_calls` 字段格式偶有不规范（如缺失 `id` 或 `arguments` 为对象而非 JSON 字符串），容易破坏下游业务解析逻辑。
- **需求追溯与阶段**：关联 PRD 需求编号 **`ADP-01`（Qwen 扩展）**、**`ADP-02`**、**`ADP-03`**，属于 **Phase 1：最小闭环网关（MVP）**（路线图编号 1.9），依赖已完成的基础对话代理 **1.6 `add-chat-completions-proxy`**。

## What Changes

- **Qwen 专属协议适配器（`ADP-01`）**：在可插拔适配器体系中新增 Qwen 适配器实现，针对 `provider="qwen"` 或托管 Qwen 系列的 OpenAI 兼容节点（如 `vllm`/`sglang`）自动生效，同时保留面向 `AnthropicAdapter` 等后续厂商的可插拔协议扩展点。
- **Prompt 消息序列规范化（`ADP-02`）**：
  - 将不支持 `developer` 角色的模型请求中的 `role="developer"` 自动转换为 `role="system"`。
  - 将多条 `system` 消息（含转换后的 `developer` 消息）按原始顺序合并为单条前置 `system` 消息，保持其余对话消息顺序不变。
  - 支持依据可选请求头 `X-Maas-Scene`（`chat` / `coding` / `rag` / `summarization` / `extraction`）按配置注入统一场景系统提示模板。
- **Tool Calling 能力校验、透传、响应标准化与可选降级（`ADP-03`）**：
  - 请求携带 `tools` 或 `tool_choice` 时，基于注册表能力矩阵 `capabilities.tool_calling` 执行前置校验：原生支持时规范透传并校验上游返回的 `tool_calls` 结构（补全缺失 `id`、规范化 `function.arguments` 为合法 JSON 字符串、确保 `finish_reason="tool_calls"`）；原生不支持时默认返回 HTTP `400 Bad Request`（`error.type="invalid_request_error"`，`error.code="tools_not_supported"`）。
  - 提供基于 Prompt 的 JSON 工具调用降级适配开关（默认关闭）：开启后对不支持原生 `tool_calling` 的模型自动将工具定义注入系统提示，并将符合约定的模型 JSON 输出还原为标准 OpenAI `tool_calls` 结构。

## Capabilities

### New Capabilities
- `prompt-tool-adapter`: 补充 Qwen 模型适配、Prompt 消息角色/系统消息规范化与场景模板注入、Tool Calling 能力校验/透传/响应结构校验及可选 Prompt JSON 降级策略。

### Modified Capabilities
<!-- 当前 openspec/specs/ 尚未归档基线规范，本 Change 全部作为 prompt-tool-adapter 的新增规范条款。 -->

## Out of Scope

- 不实现 `response_format`（`json_object` / `json_schema`）结构化输出透传与 JSON 校验（由路线图 1.10 `add-structured-output-adaptation` 负责）。
- 不实现 SSE 流式代理转发与流式 `tool_calls` 增量分片拼接（流式代理主干由路线图 1.7 `add-sse-streaming-proxy` 负责；本 Change 的请求侧规范化逻辑可被流式路径复用）。
- 不实现推理模型（DeepSeek-R1 / QwQ）`<think>...</think>` 与 `reasoning_content` 思考标签提取与清洗（由 Phase 2 路线图 2.10 `add-reasoning-content-normalization` 负责）。
- 不实现 `AnthropicAdapter` 的真实上游 HTTP 调用与协议转换（仅保持可插拔协议与注册表扩展能力）。
- 不修改对话管道 `pipeline/chat.py` 的对外鉴权、模型解析与路由响应头行为，不涉及智能路由打分、Fallback、计费或安全护栏（Phase 2/3）。
- 严格遵守 PRD §1.3 非目标：不自研推理引擎、不提供前端编排画布、不涉及支付收银台与模型微调训练。

## Impact

- **对外 API 变化**：
  - `POST /v1/chat/completions` 保持 100% OpenAI 兼容，无新增路径与破坏性变更。
  - 新增支持处理请求体中的 `messages[].role="developer"`、`tools`、`tool_choice` 及可选请求头 `X-Maas-Scene`。
  - 当目标模型不支持 `tool_calling` 且未开启降级开关时，返回 HTTP `400 Bad Request`，OpenAI 错误体为 `error.type="invalid_request_error"`、`error.code="tools_not_supported"`。
  - 当上游返回格式损坏的 `tool_calls`（如 `function.arguments` 非合法 JSON）时，映射为 HTTP `502 Bad Gateway`（`error.type="api_error"`、`error.code="upstream_error"`）。
- **数据库 Schema 变化**：无。不新增表、不修改已有表字段，无需新增 Alembic 迁移脚本（直接复用 `model_registry.capabilities` 中的 `tool_calling` 布尔标志）。
- **新增第三方依赖**：无。全部逻辑基于现有锁定技术栈（Python 3.10+、pydantic v2、标准库 `json`/`uuid`）实现。
- **受影响代码范围**：仅扩展 `src/maas_gateway/modules/adapters/`（新增 Qwen 适配器、Prompt 规范化器、Tool Calling 适配/校验器及 `AdapterService` 模型级适配器匹配），并在 `core/config.py`、`.env.example` 中补充可选场景提示模板与工具降级开关配置；不改变 `pipeline/chat.py` 对外行为。
