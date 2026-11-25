# Spec Delta

## Purpose

为 MaaS Gateway 提供可插拔的底层模型协议与流式传输适配能力，在 `POST /v1/chat/completions` 上支持 OpenAI 兼容的 SSE 零缓冲逐块透传、`usage` 采集注入及客户端断连上游取消语义，确保业务开发者在首个 Token 生成时即可低延迟消费对话结果。

## ADDED Requirements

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
