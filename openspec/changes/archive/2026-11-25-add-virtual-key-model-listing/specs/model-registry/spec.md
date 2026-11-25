# Spec Delta

## Purpose

定义 MaaS Gateway 数据面 `GET /v1/models` 接口对已注册模型的可见性过滤规则与 OpenAI 兼容响应格式，使业务开发者仅看到自身有权访问且状态可用的模型。

## ADDED Requirements

### Requirement: 数据面模型列表 OpenAI 兼容响应与内部字段隔离 (REG 场景 1)
系统 SHALL 提供 `GET /v1/models` 数据面端点，认证通过后返回 HTTP `200 OK`、响应头 `X-Maas-Trace-Id` 及 OpenAI 兼容的模型列表结构 `{"object": "list", "data": [{"id": "<model_id>", "object": "model", "created": <unix_timestamp>, "owned_by": "<provider>"}]}`，并按 `id` 升序排列。响应体 MUST NOT 暴露上游地址、密钥引用或内部上游模型名等配置字段。

#### Scenario: 查询已注册私有模型返回标准 OpenAI 格式且不泄露内部配置
- **GIVEN** 管理员已注册 `qwen-14b-private`（`provider="vllm"`、`deployment_type="private_gpu"`、`compliance_level="L3_CONFIDENTIAL"`、`health_status="active"`），且虚拟 Key 授权 `allowed_models=["qwen-14b-private"]`、`max_compliance_level="L3_CONFIDENTIAL"`
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 返回 HTTP `200` 与 `X-Maas-Trace-Id` 响应头，响应体 `object` 为 `"list"`，`data` 包含 `id="qwen-14b-private"`、`object="model"`、`owned_by="vllm"` 及整型 `created` 字段，且不包含 `api_base`、`api_key_ref`、`upstream_model`

#### Scenario: 无符合条件的模型时返回空列表
- **GIVEN** 当前虚拟 Key 的 `allowed_models` 为空列表，或所有已授权模型均不处于可用状态
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 返回 HTTP `200`，响应体为 `{"object": "list", "data": []}` 且响应头包含 `X-Maas-Trace-Id`

### Requirement: 数据面模型列表按 Key 权限、合规等级与健康状态过滤 (GW-03, REG 场景 1)
`GET /v1/models` 返回的模型列表 MUST 同时满足三项过滤条件：模型健康状态为 `active`（排除 `disabled` 与 `degraded`）；模型 `model_id` 命中虚拟 Key 的 `allowed_models` 白名单（支持通配符 `"*"`）；模型 `compliance_level` 不高于虚拟 Key 的 `max_compliance_level`（按 `L1_PUBLIC < L2_INTERNAL < L3_CONFIDENTIAL` 顺序比较）。

#### Scenario: 排除未授权模型与 disabled 或 degraded 模型
- **GIVEN** 注册表中存在 `qwen-14b-private`（`active`）、`deepseek-r1`（`active`）、`legacy-model`（`disabled`）和 `down-model`（`degraded`），虚拟 Key 的 `allowed_models` 为 `["qwen-14b-private", "legacy-model", "down-model"]` 且 `max_compliance_level="L3_CONFIDENTIAL"`
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 响应 `data` 仅包含 `qwen-14b-private`，不包含未授权的 `deepseek-r1`、已禁用的 `legacy-model` 与已降级的 `down-model`

#### Scenario: 通配符白名单与最高合规等级共同过滤
- **GIVEN** 注册表中存在 `public-fast`（`L1_PUBLIC`、`active`）、`internal-chat`（`L2_INTERNAL`、`active`）和 `qwen-14b-private`（`L3_CONFIDENTIAL`、`active`），虚拟 Key 的 `allowed_models` 为 `["*"]` 且 `max_compliance_level="L2_INTERNAL"`
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 响应 `data` 仅包含 `internal-chat` 与 `public-fast`（按 `id` 升序），不包含超出合规等级的 `qwen-14b-private`
