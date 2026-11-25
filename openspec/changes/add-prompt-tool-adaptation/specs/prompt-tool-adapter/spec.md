# Spec Delta

## Purpose

为 MaaS Gateway 提供面向多模型与多厂商的 Prompt 规范化与 Tool Calling 协议适配能力，统一处理角色映射、系统提示合并、场景模板注入以及工具调用透传、响应结构校验与可选降级，对外持续输出标准 OpenAI 兼容语义。

## ADDED Requirements

### Requirement: Qwen 模型专属协议适配路由 (ADP-01)

当客户端向 `POST /v1/chat/completions` 请求的目标模型在注册表中声明为 Qwen 提供商或部署在 OpenAI 兼容推理节点上的 Qwen 系列模型时，系统 SHALL 自动启用 Qwen 专属 Prompt 与 Tool Calling 适配逻辑，确保使用 `developer` 角色与 OpenAI `tools` 定义的请求能够被上游正确处理并返回标准 OpenAI 响应结构。

#### Scenario: `developer` Role 与 Tool Calling 适配
- **GIVEN** 注册表中存在 `model_id="qwen-14b-private"`（`provider="vllm"`、`upstream_model="Qwen2.5-14B-Instruct-AWQ"`、`capabilities.tool_calling=true`、`status="active"`），且客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送包含 `role="developer"` 消息与标准 OpenAI `tools` 定义的非流式请求
- **THEN** 网关向上游转发的请求中 `developer` 消息已转换为 `system`、`tools` 按标准 OpenAI 规范透传，且返回 HTTP `200 OK` 时响应体中的 `choices[].message.tool_calls` 符合标准 OpenAI Schema

#### Scenario: 显式声明 Qwen 提供商的模型触发同等适配
- **GIVEN** 注册表中存在 `model_id="qwen-max"`（`provider="qwen"`、`capabilities.tool_calling=true`、`status="active"`），且客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送包含 `role="developer"` 与 `tools` 的请求
- **THEN** 网关执行与 Qwen 系列一致的角色转换与工具调用适配，并以 HTTP `200 OK` 返回标准 OpenAI 响应

### Requirement: developer 角色映射与系统消息合并规范化 (ADP-02)

对于不支持原生 `developer` 角色或要求单条前置 `system` 消息的目标模型（包括 Qwen 系列及兼容推理节点），系统 MUST 将请求 `messages` 中的 `role="developer"` 映射为 `role="system"`，并将多条 `system` 消息（含由 `developer` 转换而来的消息）按原始出现顺序以双换行符 `\n\n` 合并为位于消息列表首部的单条 `system` 消息，同时保持所有非系统消息的相对顺序与内容不变。

#### Scenario: 合并多条 system 与 developer 消息为单条前置 system
- **GIVEN** 目标模型为 `qwen-14b-private`（`status="active"`），客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送包含依次为 `system("S1")`、`developer("D1")`、`user("U1")`、`system("S2")` 的消息序列
- **THEN** 发往上游推理节点的 `messages` 首条为 `role="system"` 且 `content="S1\n\nD1\n\nS2"`，第二条为 `role="user"` 且 `content="U1"`，不再包含 `developer` 角色或多余 `system` 消息

#### Scenario: 仅含用户消息时保持原样不额外插入空 system
- **GIVEN** 目标模型为 `qwen-14b-private`，且请求未携带触发场景模板注入的请求头
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送仅包含 `user` 与 `assistant` 角色的消息序列
- **THEN** 发往上游的 `messages` 保持原有角色与顺序，不额外插入空的 `system` 消息

### Requirement: 按场景注入统一系统提示模板 (ADP-02)

当客户端向 `POST /v1/chat/completions` 发送请求并携带 `X-Maas-Scene` 请求头（如 `chat`、`coding`、`rag`、`summarization`、`extraction`），且网关为该场景配置了非空系统提示模板时，系统 SHALL 将该场景系统提示前置注入至上游请求的 `system` 消息中并与请求原有系统提示合并；若未携带该请求头或对应场景未配置模板，系统 MUST 不修改原有系统消息内容。

#### Scenario: 携带已配置场景头时前置注入场景系统提示
- **GIVEN** 网关为场景 `coding` 配置了系统提示模板 `"You are a precise coding assistant."`，目标模型为 `qwen-14b-private`
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送携带请求头 `X-Maas-Scene: coding` 与 `messages=[{"role":"developer","content":"Use Python 3.10+"},{"role":"user","content":"Write a parser"}]` 的请求
- **THEN** 发往上游的 `messages[0]` 为 `role="system"`，其 `content` 以 `"You are a precise coding assistant.\n\nUse Python 3.10+"` 呈现，且原有 `user` 消息完整保留

#### Scenario: 未匹配场景模板时保持原消息不变
- **GIVEN** 网关未为场景 `chat` 配置系统提示模板，目标模型为 `qwen-14b-private`
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送携带请求头 `X-Maas-Scene: chat` 与普通用户消息的请求
- **THEN** 发往上游的 `messages` 不包含任何额外注入的系统提示，网关正常返回 HTTP `200 OK`

### Requirement: Tool Calling 能力前置校验与透传 (ADP-03)

当 `POST /v1/chat/completions` 请求包含非空 `tools` 或 `tool_choice` 参数时，系统 MUST 校验目标模型的能力矩阵 `capabilities.tool_calling` 及参数结构合法性：若模型原生支持 `tool_calling=true` 且参数合法，系统 SHALL 将 `tools` 与 `tool_choice` 按 OpenAI 格式透传至上游；若模型不支持 `tool_calling=false` 且未启用 Prompt JSON 降级开关，系统 MUST 拒绝请求并返回 HTTP `400 Bad Request`（`error.type="invalid_request_error"`，`error.code="tools_not_supported"`），不发起上游调用。

#### Scenario: 模型不支持 tool_calling 且未开启降级时返回 400
- **GIVEN** 注册表中模型 `qwen-base-no-tools` 的 `capabilities.tool_calling=false`，且网关未启用 Prompt JSON 工具调用降级开关，客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送携带 `tools` 定义的请求
- **THEN** 网关不调用上游推理节点，直接返回 HTTP `400 Bad Request`，响应体为 OpenAI 错误格式且 `error.type="invalid_request_error"`、`error.code="tools_not_supported"`，响应头包含 `X-Maas-Trace-Id`

#### Scenario: tools 参数结构非法时返回 400
- **GIVEN** 目标模型 `qwen-14b-private` 的 `capabilities.tool_calling=true`，客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送缺少 `function.name` 或 `type` 不为 `"function"` 的非法 `tools` 列表
- **THEN** 网关不调用上游推理节点，直接返回 HTTP `400 Bad Request`，响应体为 OpenAI 错误格式且 `error.type="invalid_request_error"`

#### Scenario: 原生支持 tool_calling 时完整透传 tools 与 tool_choice
- **GIVEN** 目标模型 `qwen-14b-private` 的 `capabilities.tool_calling=true`，客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送合法的 `tools` 列表与 `tool_choice="auto"`（或指定函数对象）
- **THEN** 网关向上游发送的请求体完整保留 `tools` 与 `tool_choice` 定义，并返回 HTTP `200 OK`

### Requirement: 上游 Tool Calls 响应结构校验与标准化 (ADP-03)

当上游推理响应包含 `choices[].message.tool_calls` 时，系统 MUST 校验并标准化每条工具调用条目以保证符合 OpenAI Schema：缺失 `id` 时自动生成非空唯一 `call_` 前缀标识；`type` 规范为 `"function"`；`function.name` 必须为非空字符串；`function.arguments` 若为 JSON 对象则序列化为合法 JSON 字符串，若为无法解析的非法 JSON 字符串则拒绝并返回 HTTP `502 Bad Gateway`（`error.type="api_error"`，`error.code="upstream_error"`）；存在有效 `tool_calls` 时 `finish_reason` 规范为 `"tool_calls"`。

#### Scenario: 补全缺失 id 并将对象类型 arguments 规范为 JSON 字符串
- **GIVEN** 目标模型 `qwen-14b-private` 已获授权且支持 `tool_calling=true`
- **WHEN** 上游推理节点返回的 `tool_calls` 条目缺失 `id`、`function.arguments` 为 JSON 对象 `{"city":"Beijing"}` 且 `finish_reason` 为 `"stop"`
- **THEN** 网关返回 HTTP `200 OK`，响应中该条目包含非空 `call_` 前缀的 `id`、`type="function"`、`function.arguments` 为合法 JSON 字符串 `'{"city":"Beijing"}'`，且对应 choice 的 `finish_reason` 为 `"tool_calls"`

#### Scenario: 上游返回损坏的 tool_calls 参数 JSON 映射为 502
- **GIVEN** 目标模型 `qwen-14b-private` 已获授权且支持 `tool_calling=true`
- **WHEN** 上游推理节点返回的 `tool_calls[0].function.arguments` 为非法 JSON 字符串（如 `"{invalid_json"`）或缺失 `function.name`
- **THEN** 网关返回 HTTP `502 Bad Gateway`，错误体为 OpenAI 格式（`error.type="api_error"`，`error.code="upstream_error"`），且响应头包含 `X-Maas-Trace-Id`

### Requirement: 不支持原生工具调用模型的 Prompt JSON 降级适配 (ADP-03)

当网关配置开启基于 Prompt 的 JSON 工具调用降级开关，且请求携带 `tools` 调用 `capabilities.tool_calling=false` 的模型时，系统 SHALL 将工具定义序列化为结构化 JSON 调用指令注入上游 `system` 消息并移除请求体中的 `tools` 与 `tool_choice` 字段后转发上游；若上游响应正文包含符合约定格式的工具调用 JSON，系统 MUST 将其解析转换为标准 OpenAI `tool_calls` 响应（`finish_reason="tool_calls"`），否则按普通文本对话响应返回。

#### Scenario: 启用 Prompt JSON 降级开关后完成工具调用适配
- **GIVEN** 注册表中模型 `legacy-qwen-7b` 的 `capabilities.tool_calling=false`，且网关已开启 Prompt JSON 工具调用降级开关，客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送携带 `tools`（如 `get_weather`）的请求，且上游返回的文本内容包含符合约定协议的工具调用 JSON `{"tool_calls":[{"name":"get_weather","arguments":{"city":"Urumqi"}}]}`
- **THEN** 发往上游的请求体不含 `tools`/`tool_choice` 字段且 `system` 消息包含工具调用指令，网关最终返回 HTTP `200 OK`，响应体 `choices[0].message.tool_calls` 包含标准 OpenAI 格式的 `get_weather` 调用条目且 `choices[0].finish_reason="tool_calls"`

#### Scenario: 启用 Prompt JSON 降级开关但模型返回普通文本回答
- **GIVEN** 注册表中模型 `legacy-qwen-7b` 的 `capabilities.tool_calling=false`，且网关已开启 Prompt JSON 工具调用降级开关，客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送携带 `tools` 的请求，且上游直接返回自然语言回答 `"当前无需调用任何工具。"`
- **THEN** 网关返回 HTTP `200 OK`，响应体保留原 `choices[0].message.content` 且不伪造 `tool_calls`
