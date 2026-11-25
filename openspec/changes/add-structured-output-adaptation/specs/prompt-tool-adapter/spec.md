# Spec Delta

## Purpose

为 MaaS Gateway 的协议适配层补充 OpenAI 兼容的结构化输出（Structured Outputs）能力，在私有 vLLM 推理节点与外部云模型上提供一致的 `response_format` 参数校验、能力拦截、Guided Decoding 透传及可选输出合法性校验。

## ADDED Requirements

### Requirement: 结构化输出 response_format 请求参数校验 (ADP-04)

当客户端向 `POST /v1/chat/completions` 传入 `response_format` 时，系统 SHALL 校验其符合 OpenAI Structured Outputs 规范（`type` 必须为 `text`、`json_object` 或 `json_schema`；当 `type="json_schema"` 时必须提供包含非空 `name` 与对象类型 `schema` 的 `json_schema` 定义）；格式非法时系统 MUST 返回 HTTP `400 Bad Request`（`error.type="invalid_request_error"`），且不触发上游推理调用。

#### Scenario: 合法的 text、json_object 与 json_schema 参数通过校验
- **GIVEN** 注册表中存在 `capabilities.json_schema=true` 且 `status="active"` 的模型，客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送包含合法 `response_format`（`{"type": "text"}`、`{"type": "json_object"}` 或完整 `{"type": "json_schema", "json_schema": {"name": "result", "schema": {"type": "object"}}}`）的非流式请求
- **THEN** 请求通过参数校验并进入上游转发流程，最终返回 HTTP `200 OK`

#### Scenario: json_schema 缺少必填字段或类型非法返回 400
- **GIVEN** 客户端携带已授权虚拟 Key 调用任意已注册模型
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送 `response_format={"type": "json_schema", "json_schema": {"name": "user"}}`（缺少 `schema` 对象）或不支持的 `response_format.type`（如 `"xml"`）
- **THEN** 网关直接返回 HTTP `400 Bad Request`，错误体符合 OpenAI 格式（`error.type="invalid_request_error"`），响应头携带 `X-Maas-Trace-Id`，且不触发上游推理调用

### Requirement: 模型结构化输出能力前置拦截 (ADP-04)

当请求携带 `response_format` 且 `type` 为 `json_object` 或 `json_schema` 时，系统 MUST 校验目标模型在注册表中的 `capabilities.json_schema` 标记；若目标模型不支持结构化输出，系统 SHALL 拒绝转发并返回 HTTP `400 Bad Request`（`error.type="invalid_request_error"`，`error.code="response_format_not_supported"`）；`type="text"` 不受该能力标记限制。

#### Scenario: 目标模型不支持 json_schema 时拦截结构化输出请求
- **GIVEN** 注册表中存在 `model_id="legacy-chat"`（`capabilities.json_schema=false`，`status="active"`），且客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 请求 `model="legacy-chat"` 并携带 `response_format={"type": "json_schema", "json_schema": {"name": "extract", "schema": {"type": "object"}}}` 或 `response_format={"type": "json_object"}`
- **THEN** 网关返回 HTTP `400 Bad Request`，错误体 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"response_format_not_supported"`，响应头携带 `X-Maas-Trace-Id`，且不向上游发送请求

#### Scenario: 目标模型不支持 json_schema 时允许 type=text 请求放行
- **GIVEN** 注册表中存在 `model_id="legacy-chat"`（`capabilities.json_schema=false`，`status="active"`），且客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 请求 `model="legacy-chat"` 并携带 `response_format={"type": "text"}`
- **THEN** 网关不触发能力拦截，正常将请求转发至上游并返回 HTTP `200 OK`

### Requirement: 上游 Guided Decoding 与 JSON Schema 参数适配透传 (ADP-04)

对于支持结构化输出的模型，系统 SHALL 将合法的 `response_format` 适配并透传至上游推理服务：针对标准 OpenAI 兼容上游及默认模式的 `vllm`，透传规范化后的 `response_format`（包含完整 `json_schema` 定义以启用 vLLM Guided Decoding）；当网关启用 `vllm` 传统 `guided_json` 兼容模式且请求为 `type="json_schema"` 时，系统 SHALL 将 `json_schema.schema` 映射为上游请求体顶层 `guided_json` 参数。

#### Scenario: 默认模式下向私有 vLLM 透传 json_schema 触发 Guided Decoding
- **GIVEN** 注册表中存在 `qwen-14b-private`（`provider="vllm"`，`capabilities.json_schema=true`，`status="active"`），网关使用默认 `response_format` 透传模式，且客户端已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送包含 `response_format={"type": "json_schema", "json_schema": {"name": "order", "strict": true, "schema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}}}` 的非流式请求
- **THEN** 网关发往上游 `/v1/chat/completions` 的请求体完整保留 `response_format`（含 `name`、`strict` 与 `schema`），并返回 HTTP `200 OK`、上游生成的结构化 JSON 内容及标准 `X-Maas-*` 响应头

#### Scenario: 向外部 OpenAI 兼容上游透传 json_object 参数
- **GIVEN** 注册表中存在 `deepseek-chat`（`provider="deepseek"`，`capabilities.json_schema=true`，`status="active"`），且客户端已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送包含 `response_format={"type": "json_object"}` 的非流式请求
- **THEN** 网关发往上游 `/v1/chat/completions` 的请求体保留 `response_format={"type": "json_object"}`，收到上游响应后返回 HTTP `200 OK`

#### Scenario: vLLM 启用 guided_json 兼容模式时映射 JSON Schema
- **GIVEN** 网关配置 `vllm` Guided Decoding 适配模式为 `guided_json`，且 `qwen-14b-private`（`provider="vllm"`，`capabilities.json_schema=true`）已注册并授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送包含 `response_format={"type": "json_schema", "json_schema": {"name": "order", "schema": {"type": "object", "properties": {"id": {"type": "string"}}}}}` 的请求
- **THEN** 网关发往 vLLM 上游的请求体携带顶层 `guided_json` 字段（值等于 `json_schema.schema`）且移除 `response_format` 字段，收到上游响应后返回 HTTP `200 OK`

### Requirement: 非流式结构化输出可选 JSON 合法性校验 (ADP-04)

当非流式请求指定 `response_format` 为 `json_object` 或 `json_schema` 且网关开启输出 JSON 合法性校验时，系统 SHALL 校验上游响应中普通文本候选的 `message.content` 可解析为合法 JSON（且 `json_object` 及声明 `type="object"` 的 `json_schema` 根节点为 JSON 对象）；校验失败时系统 MUST 返回 HTTP `502 Bad Gateway`（`error.type="api_error"`，`error.code="invalid_structured_output"`）。当候选为 `tool_calls` 或含 `refusal` 时，系统 SHALL 跳过正文 JSON 校验。

#### Scenario: 开启校验且上游返回合法 JSON 对象时正常返回 200
- **GIVEN** 网关开启非流式结构化输出 JSON 合法性校验，目标模型 `qwen-14b-private` 支持 `json_schema` 且客户端已获授权
- **WHEN** 客户端请求 `response_format={"type": "json_schema", "json_schema": {"name": "order", "schema": {"type": "object"}}}` 且上游返回 `choices[0].message.content='{"id":"ord_1"}'`
- **THEN** 网关校验通过并返回 HTTP `200 OK`，响应体中的 `content` 保持原样不改写

#### Scenario: 开启校验且上游返回非法 JSON 或非对象根节点时返回 502
- **GIVEN** 网关开启非流式结构化输出 JSON 合法性校验，目标模型 `qwen-14b-private` 支持 `json_schema` 且客户端已获授权
- **WHEN** 客户端请求 `response_format={"type": "json_object"}` 且上游返回不可解析为 JSON 的文本（如 `"result: {broken"`）或非对象根节点（如 `"[1, 2, 3]"`）
- **THEN** 网关返回 HTTP `502 Bad Gateway`，错误体 `error.type` 为 `"api_error"`、`error.code` 为 `"invalid_structured_output"`，且响应头携带 `X-Maas-Trace-Id`

#### Scenario: 关闭校验时透传上游原始输出
- **GIVEN** 网关关闭非流式结构化输出 JSON 合法性校验（默认配置），目标模型支持 `json_schema` 且客户端已获授权
- **WHEN** 客户端请求 `response_format={"type": "json_object"}` 且上游返回非标准 JSON 格式文本
- **THEN** 网关不执行输出 JSON 合法性校验，直接返回 HTTP `200 OK` 及上游原始响应内容

#### Scenario: 上游返回 tool_calls 或 refusal 时跳过正文 JSON 校验
- **GIVEN** 网关开启非流式结构化输出 JSON 合法性校验，目标模型支持 `json_schema` 且客户端已获授权
- **WHEN** 客户端携带 `response_format={"type": "json_schema", "json_schema": {"name": "order", "schema": {"type": "object"}}}` 请求，上游返回 `finish_reason="tool_calls"`（`content=null`）或携带非空 `message.refusal`
- **THEN** 网关跳过对 `content` 的 JSON 合法性校验，正常返回 HTTP `200 OK`
