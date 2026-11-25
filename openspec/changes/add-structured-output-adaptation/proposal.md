# Proposal: 业务开发者可以通过 response_format 请求 JSON Schema 结构化输出，从而直接获得可解析的结构化结果

## Why

在 1.6（`add-chat-completions-proxy`）建立 OpenAI 兼容非流式对话代理闭环后，业务方已可调用纳管模型进行自由文本对话，但面对信息抽取、分类打标、表单填充与下游程序消费等企业级场景，自由文本输出极易出现格式漂移与解析失败。**业务开发者**需要能够通过标准 OpenAI `response_format`（`json_object` 与 `json_schema`）向网关请求结构化输出，**从而**在私有 vLLM 推理节点与外部云模型上以统一协议触发 Guided Decoding / JSON Schema 约束，直接获得稳定可解析的结构化 JSON 结果，并在目标模型不支持结构化输出时于网关侧快速失败、避免浪费上游算力。

- **关联 PRD 需求**：`ADP-04`（Structured Outputs 适配：`response_format` 的 `json_object` 与 `json_schema` 支持、vLLM Guided Decoding / JSON Schema 透传、非流式模式下可选输出 JSON 合法性校验）；关联前置元数据 `REG-02`（模型能力矩阵 `capabilities.json_schema`）
- **所属阶段**：Phase 1（最小闭环网关 MVP，路线图编号 1.10，依赖 1.6）

## What Changes

- 在适配器层正式解析并校验 OpenAI 兼容的 `response_format` 请求参数，支持 `text`、`json_object` 与 `json_schema`（含 `name`、`schema` 及可选 `description`、`strict`）三种模式，对格式非法的 `response_format` 返回 HTTP `400`（`invalid_request_error`）。
- 在构造上游请求前检查目标模型的 `capabilities.json_schema` 能力标记：当请求使用 `json_object` 或 `json_schema` 而目标模型不支持时，拒绝转发并返回 HTTP `400 Bad Request`（`error.type="invalid_request_error"`，`error.code="response_format_not_supported"`）。
- 为 OpenAI 兼容上游及私有 vLLM 实现 Structured Outputs 参数透传与 Guided Decoding 适配：默认模式下保留标准 OpenAI `response_format`（兼容现代 vLLM OpenAI Server、SGLang、OpenAI、DeepSeek）；同时支持配置切换 `vllm` 的 `guided_json` 兼容模式，将 `json_schema.schema` 映射为 vLLM 顶层 `guided_json` 字段以适配旧版 vLLM 部署。
- 在非流式响应解析阶段提供可配置的输出 JSON 合法性校验开关：开启后校验上游返回 `choices[].message.content` 是否为合法 JSON（且 `json_object` 及声明 `type="object"` 的 `json_schema` 根节点须为 JSON 对象），校验失败返回 HTTP `502 Bad Gateway`（`error.type="api_error"`，`error.code="invalid_structured_output"`）；对 `tool_calls`、`refusal` 场景及流式响应自动跳过正文 JSON 校验。

## Capabilities

### New Capabilities
- `prompt-tool-adapter`: Structured Outputs（`response_format`）参数校验、模型 `json_schema` 能力拦截、vLLM Guided Decoding / JSON Schema 上游参数适配与非流式输出 JSON 合法性校验。

### Modified Capabilities
<!-- 当前 openspec/specs/ 为空，无已归档 Capability 需修改 -->

## Out of Scope

本 Change 严格聚焦于 `ADP-04` 的结构化输出适配，以下内容明确不做：
- **Prompt 角色规范化与 Tool Calling 适配**（`developer` role 映射、`tools`/`tool_choice` 透传与降级）：由 Change 1.9（`add-prompt-tool-adaptation`）负责。
- **SSE 流式代理及流式响应 JSON 校验**：SSE 转发由 Change 1.7（`add-sse-streaming-proxy`）负责；本 Change 在流式场景下仅保证请求侧 `response_format` 正确适配，不缓冲流式分片做 JSON 校验（遵守 `ADP-06` 零缓冲要求）。
- **Router 按 `json_schema` 能力自动选型与故障 Fallback**：`model="auto"` 的能力硬过滤与失败切换属于 Phase 2（2.1–2.3）。
- **推理模型思考标签标准化**（`<think>...</think>` / `reasoning_content` 提取）：属于 Phase 2（2.10，`ADP-05`）。
- **完整 JSON Schema Draft-2020-12 深度语义验证引擎与自动修复重试**：一期输出校验仅验证 JSON 语法合法性及根对象类型，不引入第三方 Schema 校验引擎，也不对非法输出发起二次模型重问或静默改写 `content`。
- **PRD §1.3 非目标**：不自研底层推理引擎、不做前端编排画布、不做在线支付与微调/K8s 调度。

## Impact

- **对外 API 变更**：
  - `POST /v1/chat/completions` 请求体正式定义并校验可选字段 `response_format`（`{"type": "text"}`、`{"type": "json_object"}`、`{"type": "json_schema", "json_schema": {"name": ..., "schema": ..., "description"?: ..., "strict"?: ...}}`）。
  - 新增 OpenAI 格式错误码：目标模型不支持结构化输出时返回 HTTP `400`（`error.type="invalid_request_error"`，`error.code="response_format_not_supported"`）；开启非流式输出 JSON 校验且上游返回非法 JSON 时返回 HTTP `502`（`error.type="api_error"`，`error.code="invalid_structured_output"`）。
  - 成功响应体结构与 `X-Maas-*` 响应头保持与 1.6 完全一致，无破坏性变更。
- **数据库 Schema 变更**：无（不新增表或字段，无需 Alembic 迁移；模型 `capabilities.json_schema` 直接读取 1.2 建立的进程内注册表快照）。
- **新增第三方依赖**：无（仅使用 Python 标准库 `json` 与 `pyproject.toml` 已声明的 `pydantic`）。
- **配置变更**：在 `core/config.py` 与 `.env.example` 新增可选配置项 `MAAS_ADAPTER_VALIDATE_STRUCTURED_OUTPUT`（是否开启非流式输出 JSON 合法性校验，默认 `false`）与 `MAAS_ADAPTER_VLLM_GUIDED_DECODING_MODE`（`response_format` | `guided_json`，默认 `response_format`）。
- **受影响代码包**：主要位于 `src/maas_gateway/modules/adapters/`，辅以 `src/maas_gateway/core/config.py`、`src/maas_gateway/core/errors.py`、`src/maas_gateway/pipeline/chat.py`（仅将请求上下文透传给 `adapter.parse_response`，不改变管道对外行为）及 `src/maas_gateway/main.py`（向 `AdapterService` 注入配置）。
