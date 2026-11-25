# Spec Delta: model-registry

## Purpose

维护 MaaS Gateway 纳管模型的全生命周期元数据、定价、能力矩阵、合规属性与运行状态，并通过控制面 API 支持无需重启的模型配置热更新，为数据面鉴权、智能路由、协议适配与计费提供准确、低延迟的模型视图。

## ADDED Requirements

### Requirement: 控制面 Admin Master Token 鉴权 (PRD §5.2)
所有 `/admin/v1/models` 及其子路径端点 MUST 校验请求头 `Authorization: Bearer <token>` 与系统配置的 Admin Master Token 一致；鉴权失败或服务端未配置有效 Master Token 时 MUST 返回 HTTP `401 Unauthorized` 及 OpenAI 错误格式（`type: "authentication_error"`, `code: "invalid_admin_token"`），响应头携带 `X-Maas-Trace-Id`，且错误响应与日志 MUST NOT 泄露明文 Token。

#### Scenario: 缺失或格式错误的 Authorization 头返回 401
- **GIVEN** 网关已配置有效的 Admin Master Token
- **WHEN** 客户端不携带 `Authorization` 头或携带非 `Bearer` 前缀的请求头调用 `GET /admin/v1/models`
- **THEN** 网关返回 HTTP `401 Unauthorized`，响应体为 OpenAI 错误格式且 `error.type` 为 `"authentication_error"`、`error.code` 为 `"invalid_admin_token"`，响应头包含 `X-Maas-Trace-Id`

#### Scenario: 无效的 Admin Master Token 返回 401
- **GIVEN** 网关已配置有效的 Admin Master Token
- **WHEN** 客户端携带错误的 Bearer Token 调用 `POST /admin/v1/models`
- **THEN** 网关返回 HTTP `401 Unauthorized`，`error.code` 为 `"invalid_admin_token"`，不执行任何写入操作，且响应与日志中不包含提交的明文 Token

#### Scenario: 服务端未配置 Admin Master Token 时拒绝访问
- **GIVEN** 网关运行环境未配置或配置了空字符串的 Admin Master Token
- **WHEN** 客户端携带任意 Bearer Token 调用 `GET /admin/v1/models`
- **THEN** 网关拒绝访问并返回 HTTP `401 Unauthorized`，`error.code` 为 `"invalid_admin_token"`

### Requirement: 控制面注册新模型 (REG-06, PRD §5.2)
系统 SHALL 提供 `POST /admin/v1/models` 端点注册新模型，接受模型标识、上游连接信息、`api_key_ref`、能力矩阵、计费单价、部署与合规属性及可选状态；校验通过并持久化后返回 HTTP `201 Created` 与完整模型元数据，且响应 MUST 仅包含 `api_key_ref` 而不返回解析后的真实上游密钥。`model_id` 已存在时返回 `409 Conflict`（`code: "model_already_exists"`），参数非法时返回 `400 Bad Request`（`code: "invalid_request"`）。

#### Scenario: 注册私有 RTX 4090 模型成功
- **GIVEN** 管理员持有有效的 Admin Master Token，且 `qwen-14b-private` 尚未注册
- **WHEN** 管理员调用 `POST /admin/v1/models` 提交 `model_id="qwen-14b-private"`、`provider="vllm"`、`upstream_model="Qwen2.5-14B-Instruct-AWQ"`、`api_base="http://127.0.0.1:8000/v1"`、`api_key_ref="VLLM_LOCAL_API_KEY"`、`deployment_type="private_gpu"`、`compliance_level="L3_CONFIDENTIAL"`、`context_window=8192` 及合法能力与定价字段
- **THEN** 网关返回 HTTP `201 Created` 与完整模型元数据，`health_status` 默认为 `"active"`、`currency` 默认为 `"CNY"`，响应仅含 `api_key_ref="VLLM_LOCAL_API_KEY"` 而不含任何真实密钥，响应头包含 `X-Maas-Trace-Id`

#### Scenario: 重复注册同名 model_id 返回 409
- **GIVEN** 注册表中已存在 `model_id="qwen-14b-private"`
- **WHEN** 管理员再次调用 `POST /admin/v1/models` 提交 `model_id="qwen-14b-private"`
- **THEN** 网关返回 HTTP `409 Conflict`，响应体为 OpenAI 错误格式且 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"model_already_exists"`

#### Scenario: 注册参数校验失败返回 400
- **GIVEN** 管理员持有有效的 Admin Master Token
- **WHEN** 管理员调用 `POST /admin/v1/models` 提交负数价格（如 `input_price_per_1m=-1`）、越界 `quality_tier=9` 或非法 `compliance_level`
- **THEN** 网关返回 HTTP `400 Bad Request`，响应体为 OpenAI 错误格式且 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"invalid_request"`

### Requirement: 控制面分页与过滤查询模型列表 (REG-06, PRD §5.2)
系统 SHALL 提供 `GET /admin/v1/models` 端点查询已注册模型列表，返回 HTTP `200 OK` 及包含 `data`、`has_more`、`next_cursor` 的分页结构；支持 `limit`（默认 20，范围 1–100）与 `cursor` 游标分页，以及按 `status`、`provider`、`deployment_type`、`compliance_level` 可选过滤，且列表项 MUST NOT 暴露真实上游密钥。

#### Scenario: 使用 limit 与 cursor 分页遍历模型列表
- **GIVEN** 注册表中已存在 3 个模型
- **WHEN** 管理员先调用 `GET /admin/v1/models?limit=2`，再使用返回的 `next_cursor` 调用 `GET /admin/v1/models?limit=2&cursor=<next_cursor>`
- **THEN** 第一次返回 HTTP `200 OK`、`data` 含 2 条按 `model_id` 升序排列的记录且 `has_more=true`、`next_cursor` 非空；第二次返回剩余 1 条记录且 `has_more=false`、`next_cursor=null`，两次合并无重复无遗漏

#### Scenario: 按状态与合规等级组合过滤模型列表
- **GIVEN** 注册表中同时存在 `active` 的 `L3_CONFIDENTIAL` 私有模型与 `disabled` 的 `L1_PUBLIC` 云模型
- **WHEN** 管理员调用 `GET /admin/v1/models?status=active&compliance_level=L3_CONFIDENTIAL`
- **THEN** 网关返回 HTTP `200 OK`，`data` 仅包含同时满足 `health_status="active"` 与 `compliance_level="L3_CONFIDENTIAL"` 的模型

#### Scenario: 非法分页参数返回 400
- **GIVEN** 管理员持有有效的 Admin Master Token
- **WHEN** 管理员调用 `GET /admin/v1/models?limit=0`、`limit=101` 或传入格式损坏的 `cursor`
- **THEN** 网关返回 HTTP `400 Bad Request`，`error.type` 为 `"invalid_request_error"`、`error.code` 为 `"invalid_request"`

### Requirement: 控制面查询单个模型详情 (REG-06, PRD §5.2)
系统 SHALL 提供 `GET /admin/v1/models/{model_id}` 端点返回指定模型的完整元数据；模型存在时返回 HTTP `200 OK`，不存在时返回 HTTP `404 Not Found` 及 OpenAI 错误格式（`type: "invalid_request_error"`, `code: "model_not_found"`）。

#### Scenario: 查询已存在模型返回 200
- **GIVEN** 注册表中已存在 `qwen-14b-private`
- **WHEN** 管理员调用 `GET /admin/v1/models/qwen-14b-private`
- **THEN** 网关返回 HTTP `200 OK` 及 `qwen-14b-private` 的完整元数据，定价字段保持十进制精度且不含真实上游密钥

#### Scenario: 查询不存在模型返回 404
- **GIVEN** 注册表中不存在 `non-existent-model`
- **WHEN** 管理员调用 `GET /admin/v1/models/non-existent-model`
- **THEN** 网关返回 HTTP `404 Not Found`，响应体为 OpenAI 错误格式且 `error.type` 为 `"invalid_request_error"`、`error.code` 为 `"model_not_found"`

### Requirement: 控制面部分更新模型配置 (REG-06, PRD §5.2)
系统 SHALL 提供 `PATCH /admin/v1/models/{model_id}` 端点对已注册模型执行部分字段更新（支持更新定价、状态 `active`/`degraded`/`disabled`、能力矩阵、上游地址、`api_key_ref`、上下文窗口及合规属性），未传入字段保持原值，成功返回 HTTP `200 OK` 与更新后的完整模型元数据；模型不存在返回 `404 Not Found`（`code: "model_not_found"`），尝试修改 `model_id` 或传入非法值返回 `400 Bad Request`（`code: "invalid_request"`）。

#### Scenario: 部分更新模型价格与禁用状态成功
- **GIVEN** 注册表中已存在 `qwen-14b-private`（原状态为 `active`，`context_window=8192`）
- **WHEN** 管理员调用 `PATCH /admin/v1/models/qwen-14b-private` 仅提交 `{"input_price_per_1m": "1.50000000", "health_status": "disabled"}`
- **THEN** 网关返回 HTTP `200 OK`，`input_price_per_1m` 更新为 `"1.50000000"`、`health_status` 更新为 `"disabled"`，而未提交的 `context_window` 等字段保持 `8192` 不变

#### Scenario: 更新不存在的模型返回 404
- **GIVEN** 注册表中不存在 `missing-model`
- **WHEN** 管理员调用 `PATCH /admin/v1/models/missing-model` 提交 `{"health_status": "disabled"}`
- **THEN** 网关返回 HTTP `404 Not Found`，`error.code` 为 `"model_not_found"`

#### Scenario: 更新包含非法字段值或禁止字段返回 400
- **GIVEN** 注册表中已存在 `qwen-14b-private`
- **WHEN** 管理员调用 `PATCH /admin/v1/models/qwen-14b-private` 提交 `{"model_id": "renamed-id"}` 或 `{"health_status": "unknown"}`
- **THEN** 网关返回 HTTP `400 Bad Request`，`error.type` 为 `"invalid_request_error"`、`error.code` 为 `"invalid_request"`

### Requirement: 控制面删除模型 (REG-06, PRD §5.2)
系统 SHALL 提供 `DELETE /admin/v1/models/{model_id}` 端点删除指定模型；删除成功返回 HTTP `204 No Content` 且无响应体，响应头携带 `X-Maas-Trace-Id`；目标模型不存在时返回 HTTP `404 Not Found`（`code: "model_not_found"`）。

#### Scenario: 删除已存在模型返回 204
- **GIVEN** 注册表中已存在 `qwen-14b-private`
- **WHEN** 管理员调用 `DELETE /admin/v1/models/qwen-14b-private`
- **THEN** 网关返回 HTTP `204 No Content`（无响应体）且响应头包含 `X-Maas-Trace-Id`，随后调用 `GET /admin/v1/models/qwen-14b-private` 返回 HTTP `404 Not Found`

#### Scenario: 删除不存在的模型返回 404
- **GIVEN** 注册表中不存在 `missing-model`
- **WHEN** 管理员调用 `DELETE /admin/v1/models/missing-model`
- **THEN** 网关返回 HTTP `404 Not Found`，`error.code` 为 `"model_not_found"`

### Requirement: 控制面模型写操作零重启热更新 (REG-06)
通过控制面成功完成模型的创建、部分更新或删除后，变更 MUST 无需重启网关即可立即对后续查询及网关内部模型解析生效；当写操作因校验失败或持久化异常未提交时，原有生效中的模型配置 MUST 保持不变。

#### Scenario: 创建、更新与删除模型后无需重启立即可见
- **GIVEN** 网关处于运行状态且未发生重启
- **WHEN** 管理员依次通过 `POST /admin/v1/models` 注册 `qwen-14b-private`、通过 `PATCH` 将其 `health_status` 更新为 `disabled`、再通过 `DELETE` 将其删除
- **THEN** 每次操作完成后无需重启网关，模型注册表的内存读取视图立即分别反映新增的 `qwen-14b-private`、更新后的 `disabled` 状态以及删除后不可查的状态

#### Scenario: 写操作校验失败不污染当前生效模型配置
- **GIVEN** 网关运行中且 `qwen-14b-private` 已生效（`health_status="active"`）
- **WHEN** 管理员调用 `PATCH /admin/v1/models/qwen-14b-private` 提交非法参数导致返回 `400 Bad Request`
- **THEN** 数据库与内存生效视图中的 `qwen-14b-private` 均保持原有的 `active` 状态及字段值不变
