# prompt-tool-adapter Specification

## Purpose
为 MaaS Gateway 提供可插拔的底层模型协议适配能力，屏蔽不同推理引擎与云厂商的接口差异，对外输出一致的 OpenAI 兼容对话补全语义。

## Requirements

### Requirement: 可插拔 OpenAI 兼容上游非流式对话代理 (ADP-01)

系统 SHALL 根据目标模型的 `provider` 选择对应协议适配器；针对 OpenAI 兼容上游（`vllm`、`sglang`、`openai`、`deepseek`），系统 MUST 将非流式请求体中的 `model` 替换为注册表中的 `upstream_model`，按需从环境变量引用解析上游密钥并注入 `Authorization` 头，转发至目标 `api_base` 的 `/v1/chat/completions`，并将响应体中的 `model` 规范化为网关 `model_id` 后以 HTTP `200 OK` 返回标准 OpenAI 对话补全结构。

#### Scenario: 零改造调用私有 vLLM 模型完成非流式对话
- **GIVEN** 注册表中存在 `model_id="qwen-14b-private"`（`provider="vllm"`，`upstream_model="Qwen2.5-14B-Instruct-AWQ"`，`api_base="http://127.0.0.1:8000"`，`status="active"`），且客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送标准 OpenAI 非流式请求（含 `model="qwen-14b-private"`、`messages` 与 `temperature`）
- **THEN** 网关向上游 `http://127.0.0.1:8000/v1/chat/completions` 发起请求且请求体 `model` 为 `"Qwen2.5-14B-Instruct-AWQ"`，收到上游响应后返回 HTTP `200 OK`，响应体符合 OpenAI ChatCompletion 结构（含 `id`、`object`、`created`、`choices`、`usage`），且 `model` 字段为 `"qwen-14b-private"`

#### Scenario: 上游密钥通过环境变量引用注入且不泄露至响应
- **GIVEN** 注册表中外部云模型 `deepseek-chat` 配置了 `provider="deepseek"` 与 `api_key_ref="DEEPSEEK_API_KEY"`，运行环境中该环境变量已设置非空密钥
- **WHEN** 已授权客户端请求 `POST /v1/chat/completions` 调用 `deepseek-chat`
- **THEN** 网关向上游发出的请求携带 `Authorization: Bearer <resolved_secret>` 请求头，且最终返回给客户端的响应头与响应体中不包含该上游密钥明文

#### Scenario: 无密钥引用的本地推理节点不发送空鉴权头
- **GIVEN** 本地 vLLM 模型 `qwen-14b-private` 的 `api_key_ref` 为空或对应环境变量为空字符串
- **WHEN** 已授权客户端请求 `POST /v1/chat/completions` 调用 `qwen-14b-private`
- **THEN** 网关向上游发出的请求不携带无效的 `Authorization` 头并正常完成推理转发

#### Scenario: 未注册对应 provider 适配器返回 502
- **GIVEN** 注册表中存在模型 `claude-reserved`，其 `provider` 为尚未启用实现的提供商标识（如 `"anthropic"`），且客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 请求 `model="claude-reserved"`
- **THEN** 系统返回 HTTP `502 Bad Gateway`，错误体为 OpenAI 格式（`error.type="api_error"`，`error.code="upstream_error"`），不抛出未捕获异常

### Requirement: 上游推理故障与超时统一错误映射 (ADP-01)

系统 MUST 将上游推理调用失败统一映射为标准 OpenAI 错误格式且禁止泄露上游密钥或内部堆栈：上游返回 `5xx`、网络/连接异常、上游鉴权拒绝（`401`/`403`）或响应体无法解析为合法 JSON 时返回 HTTP `502 Bad Gateway`（`type="api_error"`，`code="upstream_error"`）；上游请求超时时返回 HTTP `504 Gateway Timeout`（`type="api_error"`，`code="upstream_timeout"`）；上游返回 `400`/`422` 时返回 HTTP `400 Bad Request`（`type="invalid_request_error"`，`code="upstream_bad_request"`）。

#### Scenario: 上游返回 5xx 或连接失败映射为 502
- **GIVEN** 客户端携带已授权虚拟 Key 调用 `qwen-14b-private`
- **WHEN** 上游推理节点返回 HTTP `500` 或发生网络连接中断
- **THEN** 网关返回 HTTP `502 Bad Gateway`，错误体 `error.type` 为 `"api_error"`、`error.code` 为 `"upstream_error"`，且响应头包含 `X-Maas-Trace-Id`

#### Scenario: 上游响应超时映射为 504
- **GIVEN** 客户端携带已授权虚拟 Key 调用 `qwen-14b-private`
- **WHEN** 上游推理节点在配置的读取超时时间内未返回响应
- **THEN** 网关返回 HTTP `504 Gateway Timeout`，错误体 `error.type` 为 `"api_error"`、`error.code` 为 `"upstream_timeout"`，且响应头包含 `X-Maas-Trace-Id`

#### Scenario: 上游返回 400 参数错误映射为 400
- **GIVEN** 客户端携带已授权虚拟 Key 调用 `qwen-14b-private`
- **WHEN** 上游推理节点返回 HTTP `400`（如超出上下文长度或参数不被上游接受）
- **THEN** 网关返回 HTTP `400 Bad Request`，错误体 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"upstream_bad_request"`，且不泄露上游鉴权信息或内部堆栈

### Requirement: OpenAI 兼容 SSE 流式零缓冲逐块透传 (ADP-06)

当客户端向 `POST /v1/chat/completions` 发送 `stream: true` 且通过认证、模型存在性、授权与可用性校验后，系统 SHALL 以 HTTP `200 OK` 与 `Content-Type: text/event-stream; charset=utf-8` 响应，附带 `Cache-Control: no-cache`、`X-Accel-Buffering: no` 及标准网关头（`X-Maas-Trace-Id`、`X-Maas-Model-Used`、`X-Maas-Route-Reason`、`X-Maas-Fallback-Used: false`），并 MUST 将上游返回的每个 SSE 事件逐块零缓冲转发给客户端，同时将每个数据块中的 `model` 字段规范化为网关 `model_id`，直至转发 `data: [DONE]` 终止帧。

#### Scenario: 流式对话逐块透传并规范化模型名称与响应头
- **GIVEN** 注册表中存在 `model_id="qwen-14b-private"`（`upstream_model="Qwen2.5-14B-Instruct-AWQ"`，`capabilities.streaming=true`，`status="active"`），且客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送 `model="qwen-14b-private"`、`stream=true` 的请求，上游依次推送 3 个 `chat.completion.chunk` SSE 事件与 `data: [DONE]`
- **THEN** 网关在收到上游首个事件后立即开始响应 HTTP `200 OK`，响应头包含 `Content-Type: text/event-stream; charset=utf-8`、`Cache-Control: no-cache`、`X-Accel-Buffering: no`、`X-Maas-Trace-Id`、`X-Maas-Model-Used: qwen-14b-private`、`X-Maas-Route-Reason` 与 `X-Maas-Fallback-Used: false`，客户端按序逐块收到 3 个 `model="qwen-14b-private"` 的 SSE 数据帧及 `data: [DONE]` 终止帧

#### Scenario: 流式响应体严禁泄露上游密钥明文
- **GIVEN** 注册表中外部云模型配置了环境变量密钥引用且支持流式输出，客户端虚拟 Key 已获授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发起 `stream=true` 请求并完成流式接收
- **THEN** 网关向上游请求注入解析后的 `Authorization: Bearer <secret>` 头，且返回给客户端的 HTTP 响应头与全部 SSE 事件中不包含该上游密钥明文

### Requirement: 流式请求自动注入 usage 统计选项与缺失估算 (ADP-06)

针对支持 OpenAI 兼容流式协议的上游，系统 MUST 在转发 `stream: true` 请求时自动注入 `stream_options.include_usage = true`（保留客户端传入的其他 `stream_options` 字段），以确保上游在流末端返回精确 Token 用量；当上游流式响应未返回 `usage` 字段（如旧版推理引擎或提前结束）时，系统 SHALL 正常完成 SSE 转发，并基于输入与已输出文本计算启发式估算 Token 用量且标记为估算值，供后续计量与可观测旁路消费。

#### Scenario: 未传 stream_options 时自动注入 include_usage
- **GIVEN** 客户端已获授权调用支持流式的 OpenAI 兼容模型，且请求体设置 `stream=true` 但未包含 `stream_options`
- **WHEN** 客户端调用 `POST /v1/chat/completions`
- **THEN** 网关转发至上游的请求体中包含 `stream: true` 与 `stream_options: {"include_usage": true}`，并将上游末端返回的包含 `usage` 的 SSE 数据块透传给客户端

#### Scenario: 客户端显式传入 stream_options 时保留已有字段并强制开启 include_usage
- **GIVEN** 客户端已获授权调用支持流式的 OpenAI 兼容模型，且请求体携带 `stream=true` 与 `stream_options: {"continuous_usage_stats": false}`
- **WHEN** 客户端调用 `POST /v1/chat/completions`
- **THEN** 网关转发至上游的请求体保留 `continuous_usage_stats: false` 并设置 `include_usage: true`

#### Scenario: 上游流式响应缺失 usage 时正常完成转发并产出估算标记
- **GIVEN** 上游推理节点响应了正常的多个 SSE 内容帧与 `data: [DONE]`，但所有数据帧中均未包含 `usage` 对象
- **WHEN** 客户端完成 `POST /v1/chat/completions`（`stream=true`）流式接收
- **THEN** 客户端仍完整收到所有内容帧与 `data: [DONE]`，同时网关内部流式结束上下文记录非负的估算 `prompt_tokens` 与 `completion_tokens` 且标记 `is_estimated=true`

### Requirement: 目标模型流式能力校验与拦截 (ADP-06)

当客户端向 `POST /v1/chat/completions` 发送 `stream: true` 请求时，系统 SHALL 在调用上游前校验目标模型的能力矩阵；若目标模型的 `capabilities.streaming` 为 `false`，系统 MUST 拒绝请求并返回 HTTP `400 Bad Request` 及 OpenAI 错误格式（`error.type="invalid_request_error"`，`error.code="streaming_not_supported"`），不触发任何上游网络请求。

#### Scenario: 目标模型不支持流式输出时返回 400
- **GIVEN** 注册表中存在已授权且状态为 `active` 的模型 `batch-only-model`，其 `capabilities.streaming` 为 `false`
- **WHEN** 客户端携带有效虚拟 Key 向 `POST /v1/chat/completions` 发送 `model="batch-only-model"` 与 `stream=true`
- **THEN** 网关不向上游发起调用，直接返回 HTTP `400 Bad Request`，响应体为 OpenAI 错误格式（`error.type="invalid_request_error"`，`error.code="streaming_not_supported"`），且响应头包含 `X-Maas-Trace-Id`

### Requirement: 客户端断连时取消上游推理流 (NFR-Streaming)

当客户端在 SSE 流式响应尚未结束前主动断开连接或取消请求时，系统 MUST 立即中止读取并关闭对应的上游流式连接，避免上游推理引擎继续生成无用 Token 造成 GPU 算力浪费，且不得在服务端产生未关闭连接泄漏或未捕获异常。

#### Scenario: 客户端在接收部分 Token 后断连立即取消上游流
- **GIVEN** 客户端已通过 `POST /v1/chat/completions`（`stream=true`）建立流式连接，上游正持续推送 SSE 数据块
- **WHEN** 客户端在收到前 2 个数据块后主动关闭连接
- **THEN** 网关检测到客户端断连并立即关闭上游流式连接，停止继续消费后续上游数据，同时记录包含 `trace_id` 的流取消日志（不含明文密钥）

### Requirement: 流式请求建立前与传输中上游异常处理 (ADP-06)

系统 MUST 区分流式响应「建立前」与「传输中」两类上游异常：在收到上游 `200 OK` 响应头前发生超时、连接失败或非 `2xx` 响应时，系统 MUST 返回标准 OpenAI HTTP 错误（超时返回 `504 upstream_timeout`、上游 `5xx`/`401`/`403`/连接异常返回 `502 upstream_error`、上游 `400`/`422` 返回 `400 upstream_bad_request`）；在已向客户端输出 HTTP `200` SSE 头后的传输阶段若上游连接意外中断或超时，系统 MUST 立即关闭上游连接、记录结构化错误日志（含 `trace_id`），并向客户端发送标准 OpenAI 错误格式的 SSE 事件帧后安全结束响应流。

#### Scenario: 流式建连前上游返回 5xx 或超时返回标准 HTTP 错误
- **GIVEN** 客户端向 `POST /v1/chat/completions` 发送 `stream=true` 请求，且通过鉴权与模型能力校验
- **WHEN** 上游在返回响应头前发生读取超时或返回 HTTP `503`
- **THEN** 网关在超时场景下返回 HTTP `504 Gateway Timeout`（`error.code="upstream_timeout"`），在 `503` 场景下返回 HTTP `502 Bad Gateway`（`error.code="upstream_error"`），且均携带 `X-Maas-Trace-Id`

#### Scenario: 流式传输中途上游异常中断安全收尾
- **GIVEN** 客户端已收到 HTTP `200 OK` 响应头及首个 SSE 内容块
- **WHEN** 上游推理连接在发送 `data: [DONE]` 前意外断开或触发读超时
- **THEN** 网关立即释放上游流连接，记录包含 `trace_id` 的错误日志，并向客户端输出一条包含 OpenAI `error` 对象（`error.code="upstream_error"` 或 `"upstream_timeout"`）的 SSE `data:` 事件后正常关闭响应流，不导致连接挂死或未捕获异常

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

### Requirement: 推理模型思考内容标准化 (ADP-05)

Adapter SHALL 支持按 `MAAS_ADAPTER_REASONING_MODE`（`separate | strip | passthrough`，默认 `separate`）统一处理推理模型输出的 `<think>...</think>` 标签与 `reasoning_content` 字段，覆盖非流式与 SSE 流式响应；流式处理 MUST 正确处理跨 chunk 拆分的标签边界并保持低延迟转发。

#### Scenario: separate 模式将 <think> 提取至 reasoning_content 并返回干净 content
- **GIVEN** 网关配置 `MAAS_ADAPTER_REASONING_MODE=separate`，上游返回 `content="<think>step 1</think>Final answer"`
- **WHEN** 客户端完成一次非流式对话请求
- **THEN** 响应中 `message.content` 为 `"Final answer"`，`message.reasoning_content` 为 `"step 1"`

#### Scenario: strip 模式剥离思考标签与 reasoning_content 仅返回纯 content
- **GIVEN** 网关配置 `MAAS_ADAPTER_REASONING_MODE=strip`，上游返回含 `<think>...</think>` 或 `reasoning_content` 字段的响应
- **WHEN** 客户端完成一次非流式或流式对话请求
- **THEN** 客户端仅收到剥离思考过程后的干净 `content`，不包含 `<think>` 标签与 `reasoning_content` 字段

#### Scenario: 流式响应跨 chunk 拆分 <think> 标签时正确分离内容
- **GIVEN** 网关配置 `MAAS_ADAPTER_REASONING_MODE=separate`，上游 SSE 依次下发 `"<thi"`、`"nk>plan</th"`、`"ink>Hello"`
- **WHEN** 客户端消费完整 SSE 流
- **THEN** 拼接后的 `delta.reasoning_content` 为 `"plan"`，拼接后的 `delta.content` 为 `"Hello"`
