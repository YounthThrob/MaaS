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
