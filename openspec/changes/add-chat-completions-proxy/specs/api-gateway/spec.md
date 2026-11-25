# Spec Delta

## Purpose

为企业级 MaaS Gateway 提供 OpenAI 兼容的数据面接入入口，负责虚拟 Key 身份鉴权、租户与模型级权限控制及标准网关响应头治理。

## ADDED Requirements

### Requirement: 非流式对话补全数据面入口与请求校验 (PRD §5.1)

系统 SHALL 暴露 `POST /v1/chat/completions` 接口接收 OpenAI 兼容的非流式对话补全请求，校验必填字段 `model` 与非空 `messages`。当请求未携带有效虚拟 Key 时，系统 MUST 返回 HTTP `401 Unauthorized`（`type="authentication_error"`，`code="invalid_api_key"`）；当参数缺失或非法、或在本阶段请求 `stream=true` 时，系统 MUST 返回 HTTP `400 Bad Request` 及 OpenAI 格式错误体（`type="invalid_request_error"`）。

#### Scenario: 未认证请求调用对话接口返回 401
- **GIVEN** 客户端未携带 `Authorization` 请求头或携带已吊销/无效的虚拟 Key
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送对话请求
- **THEN** 系统返回 HTTP `401 Unauthorized`，错误体为 OpenAI 格式且 `error.code` 为 `"invalid_api_key"`，同时响应头包含 `X-Maas-Trace-Id`，不触发上游推理调用

#### Scenario: 缺失必填字段或空消息列表返回 400
- **GIVEN** 客户端携带有效的虚拟 Key
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送 `messages` 为空数组或缺少 `model` 字段的请求体
- **THEN** 系统返回 HTTP `400 Bad Request`，错误体为 OpenAI 格式且 `error.type` 为 `"invalid_request_error"`，不触发上游推理调用

#### Scenario: 本阶段请求流式模式返回 400
- **GIVEN** 客户端携带有效虚拟 Key 且目标模型已注册并授权
- **WHEN** 客户端向 `POST /v1/chat/completions` 发送 `stream=true` 的请求
- **THEN** 系统返回 HTTP `400 Bad Request`，错误体 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"streaming_not_supported"`，不触发上游推理调用

### Requirement: 对话请求显式模型解析与可用性校验 (PRD §5.1)

系统 SHALL 在显式模型调用模式下校验请求体 `model` 是否已在模型注册表中注册且处于可用状态。若 `model` 未注册（包括 Phase 1 尚未启用的 `"auto"` 策略名），系统 MUST 返回 HTTP `404 Not Found`（`type="invalid_request_error"`，`code="model_not_found"`）；若模型存在且已授权但状态为 `disabled`，系统 MUST 返回 HTTP `503 Service Unavailable`（`type="api_error"`，`code="model_unavailable"`），且均不触发上游推理调用。

#### Scenario: 请求未注册模型或 auto 返回 404
- **GIVEN** 客户端携带有效的虚拟 Key，且 `"auto"` 与 `"unknown-model"` 均未在模型注册表中注册
- **WHEN** 客户端分别携带 `model="auto"` 或 `model="unknown-model"` 调用 `POST /v1/chat/completions`
- **THEN** 系统返回 HTTP `404 Not Found`，错误体 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"model_not_found"`，不触发上游推理调用

#### Scenario: 请求已禁用模型返回 503
- **GIVEN** 模型 `qwen-14b-disabled` 已在模型注册表中注册、当前状态为 `disabled`，且客户端虚拟 Key 拥有该模型权限
- **WHEN** 客户端携带该 Key 请求 `POST /v1/chat/completions` 且 `model="qwen-14b-disabled"`
- **THEN** 系统返回 HTTP `503 Service Unavailable`，错误体 `error.type` 为 `"api_error"`、`error.code` 为 `"model_unavailable"`，不触发上游推理调用

### Requirement: 对话请求虚拟 Key 模型白名单越权拦截 (GW-03)

系统 MUST 在向任何上游推理节点发起调用前，校验当前虚拟 Key 的 `allowed_models` 权限（支持具体模型 ID 白名单或通配符 `"*"`）。当请求的 `model` 不在虚拟 Key 的授权范围内时，系统 MUST 直接拒绝并返回 HTTP `403 Forbidden` 及 OpenAI 格式错误体（`type="invalid_request_error"`，`code="model_not_allowed"`），不得触发上游推理调用。

#### Scenario: 虚拟 Key 认证与模型越权拦截
- **GIVEN** 租户 A 的虚拟 Key 仅授权访问 `["qwen-14b"]`，且模型 `deepseek-r1` 已在模型注册表中注册
- **WHEN** 客户端携带该 Key 向 `POST /v1/chat/completions` 请求 `model="deepseek-r1"`
- **THEN** 网关直接返回 HTTP `403 Forbidden`，错误体 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"model_not_allowed"`，且不触发任何上游推理调用

#### Scenario: 通配符白名单虚拟 Key 允许调用已注册可用模型
- **GIVEN** 租户 B 的虚拟 Key 配置 `allowed_models=["*"]`，且模型 `qwen-14b-private` 已注册且状态为 `active`
- **WHEN** 客户端携带该 Key 向 `POST /v1/chat/completions` 请求 `model="qwen-14b-private"`
- **THEN** 网关通过权限校验并将请求转发至对应上游推理节点，返回 HTTP `200 OK`

### Requirement: 对话补全响应标准网关返回头 (PRD §5.1)

系统 MUST 在每次 `POST /v1/chat/completions` 成功响应中写入 `X-Maas-Trace-Id`、`X-Maas-Model-Used`（实际执行推理的注册 `model_id`）、`X-Maas-Route-Reason`（显式模式结构化 JSON，包含 `"strategy":"explicit"` 与 `"selected"` 字段）以及 `X-Maas-Fallback-Used: false` 响应头。

#### Scenario: 显式模型调用成功返回全部标准网关响应头
- **GIVEN** 客户端携带有效且已授权的虚拟 Key 调用已注册可用模型 `qwen-14b-private`
- **WHEN** 上游推理节点成功返回非流式对话补全结果
- **THEN** 网关返回 HTTP `200 OK`，响应头包含非空 32 位十六进制 `X-Maas-Trace-Id`、`X-Maas-Model-Used: qwen-14b-private`、`X-Maas-Fallback-Used: false`，且 `X-Maas-Route-Reason` 可解析为包含 `"strategy": "explicit"` 与 `"selected": "qwen-14b-private"` 的 JSON 对象
