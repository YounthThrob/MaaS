# api-gateway Specification

## Purpose
提供 MaaS Gateway 入口层的基础运行契约，涵盖网关自身存活探针接口与全局统一的 OpenAI 兼容错误响应格式，确保运维探活与外部业务方错误处理行为一致、安全且可预期。

## Requirements

### Requirement: 网关存活检查端点 (PRD §5.1)

系统 SHALL 暴露无需认证的 `GET /health` 存活检查端点；当网关服务完成启动并可接受流量时，MUST 返回 HTTP `200 OK` 及包含 `{"status": "ok"}` 的 JSON 响应体。

#### Scenario: 网关正常运行时查询存活状态
- **GIVEN** 网关服务已完成启动初始化并处于运行状态
- **WHEN** 运维人员发起不携带任何认证头的 `GET /health` 请求
- **THEN** 网关返回 HTTP `200 OK`，`Content-Type` 为 `application/json`，响应体为 `{"status": "ok"}`，且响应头包含 `X-Maas-Trace-Id`

### Requirement: 统一 OpenAI 兼容错误响应格式 (AGENTS §5.5)

网关返回的所有 4xx 与 5xx 错误响应 MUST 采用 OpenAI 兼容 JSON 封装格式 `{"error": {"message": "<english-message>", "type": "<error-type>", "param": <string|null>, "code": "<error-code>"}}`，其中 `message` 使用英文，且响应体 MUST NOT 泄露内部堆栈、密钥或未脱敏敏感信息。

#### Scenario: 访问未注册路径返回 404 OpenAI 错误格式
- **GIVEN** 网关处于运行状态
- **WHEN** 客户端请求未注册的路径（例如 `GET /v1/nonexistent`）
- **THEN** 网关返回 HTTP `404 Not Found`，响应体符合 OpenAI 错误格式，其中 `error.type` 为 `invalid_request_error`、`error.code` 为 `not_found`、`error.param` 为 `null` 且 `error.message` 为非空英文提示

#### Scenario: 使用不支持的 HTTP 方法返回 405 OpenAI 错误格式
- **GIVEN** 网关处于运行状态
- **WHEN** 客户端对仅支持 GET 的 `/health` 发起 `POST /health` 请求
- **THEN** 网关返回 HTTP `405 Method Not Allowed`，响应体符合 OpenAI 错误格式，其中 `error.type` 为 `invalid_request_error`、`error.code` 为 `method_not_allowed`、`error.param` 为 `null`

#### Scenario: 请求参数校验失败返回 400 OpenAI 错误格式
- **GIVEN** 网关暴露的接口接收到类型不合法或缺失必填项的请求参数
- **WHEN** 请求在参数校验阶段失败
- **THEN** 网关返回 HTTP `400 Bad Request`，响应体符合 OpenAI 错误格式，其中 `error.type` 为 `invalid_request_error`、`error.code` 为 `invalid_request`，`error.param` 为出错参数名或 `null`

#### Scenario: 未预期内部异常返回 500 且隐藏堆栈信息
- **GIVEN** 网关处理请求过程中发生未预期的内部异常
- **WHEN** 全局错误处理机制捕获该异常并生成响应
- **THEN** 网关返回 HTTP `500 Internal Server Error`，响应体为 `{"error": {"message": "Internal server error", "type": "server_error", "param": null, "code": "internal_error"}}`，且不包含异常堆栈、源代码路径或环境变量值

### Requirement: 租户与成本中心控制面管理 (GW-01)

系统 SHALL 提供 `POST /admin/v1/tenants`、`GET /admin/v1/tenants`、`POST /admin/v1/cost-centers` 与 `GET /admin/v1/cost-centers` 控制面端点，用于创建与分页查询（`limit` + `cursor`）租户及成本中心。创建成本中心时 MUST 校验所属 `tenant_id` 存在；查询成本中心时 MUST 支持按 `tenant_id` 过滤隔离；所有响应 MUST 携带 `X-Maas-Trace-Id` 响应头。

#### Scenario: 创建租户并分页查询
- **GIVEN** 平台管理员持有有效的 Admin Master Token
- **WHEN** 管理员调用 `POST /admin/v1/tenants` 提交 `name="rd-team"`，随后调用 `GET /admin/v1/tenants?limit=10`
- **THEN** 创建接口返回 HTTP `201 Created`，生成以 `ten_` 为前缀的租户 ID、默认 `status="active"` 与 `default_compliance_level="L1_PUBLIC"`；列表接口返回 HTTP `200 OK` 并包含该租户记录，且两次响应均携带 `X-Maas-Trace-Id` 响应头

#### Scenario: 为已存在租户创建成本中心并按租户隔离查询
- **GIVEN** 系统中已存在租户 A（`ten_a`）与租户 B（`ten_b`），且各自建有成本中心
- **WHEN** 管理员调用 `POST /admin/v1/cost-centers` 为 `ten_a` 创建 `name="cc-ai"`、`monthly_budget="1000.00000000"` 的成本中心，并调用 `GET /admin/v1/cost-centers?tenant_id=ten_a`
- **THEN** 创建接口返回 HTTP `201 Created`，生成以 `cc_` 为前缀的 ID 且默认 `current_spend="0.00000000"`、`limit_action="hard_limit"`；查询接口返回 HTTP `200 OK` 且仅包含 `ten_a` 下的成本中心，不含 `ten_b` 数据

#### Scenario: 为不存在的租户创建成本中心返回 404
- **GIVEN** 租户 ID `ten_nonexistent` 不存在
- **WHEN** 管理员调用 `POST /admin/v1/cost-centers` 指定 `tenant_id="ten_nonexistent"`
- **THEN** 系统返回 HTTP `404 Not Found`，响应体为标准 OpenAI 错误格式（`error.type="invalid_request_error"`、`error.code="tenant_not_found"`），且携带 `X-Maas-Trace-Id` 响应头

### Requirement: 租户与虚拟 Key 控制面鉴权隔离 (GW-01)

系统 MUST 要求所有 `/admin/v1/tenants`、`/admin/v1/cost-centers` 与 `/admin/v1/keys` 控制面端点在 `Authorization` 请求头中提供有效的 Admin Master Token（`Bearer <token>`）。当认证头缺失、格式错误或 Token 不匹配时，系统 MUST 返回 HTTP `401 Unauthorized` 及标准 OpenAI 错误格式（`error.type="authentication_error"`、`error.code="invalid_api_key"`）。

#### Scenario: 缺失或错误的 Admin Token 被拒绝访问
- **GIVEN** 调用方未携带 `Authorization` 头或携带无效的 Bearer Token
- **WHEN** 调用方请求 `GET /admin/v1/tenants` 或 `POST /admin/v1/keys`
- **THEN** 系统返回 HTTP `401 Unauthorized`，错误体符合 OpenAI 错误格式且 `error.type="authentication_error"`、`error.code="invalid_api_key"`，响应头包含 `X-Maas-Trace-Id`

### Requirement: 虚拟 Key 签发、加盐哈希存储与一次性明文返回 (GW-02)

系统 SHALL 通过 `POST /admin/v1/keys` 为指定租户及其归属的成本中心签发格式为 `sk-maas-<random>` 的虚拟 Key（ID 前缀 `key_`）。系统 MUST 仅持久化其加盐 SHA-256 哈希与脱敏前缀（`sk-maas-<prefix>...`），明文 `api_key` MUST 仅在签发响应中返回一次；后续 `GET /admin/v1/keys` 列表查询与服务端日志 MUST NOT 暴露明文 Key 或哈希值。

#### Scenario: 成功签发虚拟 Key 并仅在创建时返回一次明文
- **GIVEN** 租户 `ten_a` 及其下属成本中心 `cc_a` 均已存在
- **WHEN** 管理员调用 `POST /admin/v1/keys` 为 `ten_a` 与 `cc_a` 签发虚拟 Key，随后调用 `GET /admin/v1/keys?tenant_id=ten_a`
- **THEN** 创建接口返回 HTTP `201 Created`，包含 `key_` 前缀的 `id`、以 `sk-maas-` 开头的明文 `api_key` 以及脱敏 `key_prefix`；列表接口返回 HTTP `200 OK`，对应条目包含 `key_prefix` 但不包含 `api_key` 或 `key_hash` 字段，且数据库与日志中不存明文 Key

#### Scenario: 成本中心不存在或跨租户归属时拒绝签发
- **GIVEN** 成本中心 `cc_b` 归属于租户 `ten_b`，而非目标租户 `ten_a`
- **WHEN** 管理员调用 `POST /admin/v1/keys` 提交 `tenant_id="ten_a"` 与 `cost_center_id="cc_b"`
- **THEN** 系统拒绝签发并返回 HTTP `400 Bad Request`，响应体为 OpenAI 错误格式（`error.type="invalid_request_error"`、`error.code="cost_center_tenant_mismatch"`）；若 `cost_center_id` 不存在则返回 HTTP `404 Not Found`（`error.code="cost_center_not_found"`）

### Requirement: 虚拟 Key 细粒度权限与配额属性配置 (GW-03)

系统 SHALL 支持在 `POST /admin/v1/keys` 中配置虚拟 Key 的细粒度权限与限制属性，包括 `allowed_models`（非空模型白名单或 `["*"]`）、`max_compliance_level`（缺省时继承所属租户的 `default_compliance_level`）、`rpm_limit`、`tpm_limit`、`key_budget` 与 `expires_at`。当参数不合法时，系统 MUST 返回 HTTP `400 Bad Request` 及 OpenAI 错误格式（`error.code="invalid_key_config"`）。

#### Scenario: 签发携带完整权限与配额属性的虚拟 Key
- **GIVEN** 租户 `ten_a`（`default_compliance_level="L2_INTERNAL"`）与成本中心 `cc_a` 已存在
- **WHEN** 管理员调用 `POST /admin/v1/keys` 指定 `allowed_models=["qwen-14b-private"]`、`max_compliance_level="L3_CONFIDENTIAL"`、`rpm_limit=60`、`tpm_limit=100000`、`expires_at` 为未来 UTC 时间
- **THEN** 系统返回 HTTP `201 Created`，响应与后续 `GET /admin/v1/keys` 均准确返回上述权限与限流配置且 `status="active"`

#### Scenario: 非法权限配置或已过期的 expires_at 被拒绝
- **GIVEN** 租户 `ten_a` 与成本中心 `cc_a` 已存在
- **WHEN** 管理员调用 `POST /admin/v1/keys` 提交空列表 `allowed_models=[]`，或提交 `rpm_limit=0`，或提交早于当前 UTC 时间的 `expires_at`
- **THEN** 系统返回 HTTP `400 Bad Request`，响应体符合 OpenAI 错误格式（`error.type="invalid_request_error"`、`error.code="invalid_key_config"`）

### Requirement: 虚拟 Key 吊销生命周期管理 (GW-03)

系统 SHALL 提供 `POST /admin/v1/keys/{key_id}/revoke` 端点将指定虚拟 Key 的状态切换为 `revoked`。吊销操作 MUST 保持幂等（对已吊销的 Key 再次调用仍返回 HTTP `200 OK` 及 `status="revoked"`）；若 `key_id` 不存在，系统 MUST 返回 HTTP `404 Not Found` 及 OpenAI 错误格式（`error.code="key_not_found"`）。

#### Scenario: 吊销活跃虚拟 Key 并在查询中反映状态变化
- **GIVEN** 虚拟 Key `key_123` 当前处于 `active` 状态
- **WHEN** 管理员调用 `POST /admin/v1/keys/key_123/revoke`
- **THEN** 系统返回 HTTP `200 OK` 且响应体中 `status="revoked"`，随后调用 `GET /admin/v1/keys` 查询该 Key 时状态同样为 `revoked`

#### Scenario: 重复吊销已吊销的虚拟 Key 保持幂等
- **GIVEN** 虚拟 Key `key_123` 已处于 `revoked` 状态
- **WHEN** 管理员再次调用 `POST /admin/v1/keys/key_123/revoke`
- **THEN** 系统返回 HTTP `200 OK` 且响应体中 `status="revoked"`

#### Scenario: 吊销不存在的虚拟 Key 返回 404
- **GIVEN** 虚拟 Key ID `key_missing` 在系统中不存在
- **WHEN** 管理员调用 `POST /admin/v1/keys/key_missing/revoke`
- **THEN** 系统返回 HTTP `404 Not Found`，响应体为 OpenAI 错误格式（`error.type="invalid_request_error"`、`error.code="key_not_found"`）

### Requirement: 数据面虚拟 Key Bearer 认证 (GW-02)
数据面接口（含 `GET /v1/models`）MUST 要求客户端通过 `Authorization: Bearer <virtual_key>` 请求头提供有效虚拟 Key，系统 MUST 通过加盐哈希与常量时间比对校验凭证，且在错误响应与日志中绝不泄露明文虚拟 Key。缺失认证头、非 Bearer 格式或无效虚拟 Key MUST 返回 HTTP `401 Unauthorized` 及 OpenAI 格式错误体（`type="authentication_error"`、`code="invalid_api_key"`），并携带 `X-Maas-Trace-Id` 响应头。

#### Scenario: 有效虚拟 Key 通过数据面认证
- **GIVEN** 系统中存在状态为 `active`、未过期且所属租户启用的虚拟 Key
- **WHEN** 客户端携带 `Authorization: Bearer <virtual_key>` 调用 `GET /v1/models`
- **THEN** 认证通过并返回 HTTP `200`，响应头包含 `X-Maas-Trace-Id`，且请求日志记录 `tenant_id` 与 `key_id` 而不包含明文虚拟 Key

#### Scenario: 缺失或格式非法的 Authorization 请求头返回 401
- **GIVEN** 客户端未提供 `Authorization` 请求头，或提供了非 `Bearer <token>` 格式（含空 Token）的请求头
- **WHEN** 客户端调用 `GET /v1/models`
- **THEN** 系统 MUST 返回 HTTP `401`，响应头包含 `X-Maas-Trace-Id`，响应体为 OpenAI 错误格式且 `error.type` 为 `"authentication_error"`、`error.code` 为 `"invalid_api_key"`

#### Scenario: 不存在的虚拟 Key 返回 401 且不泄露明文
- **GIVEN** 客户端构造了一个系统中不存在的虚拟 Key（如 `sk-maas-invalid000000`）
- **WHEN** 客户端携带 `Authorization: Bearer sk-maas-invalid000000` 调用 `GET /v1/models`
- **THEN** 系统 MUST 返回 HTTP `401`，错误码为 `"invalid_api_key"`，且响应体与结构化日志均不包含 `sk-maas-invalid000000` 明文

### Requirement: 虚拟 Key 吊销与过期状态校验及缓存即时失效 (GW-03)
数据面虚拟 Key 认证 MUST 校验凭证状态为 `active`、未超过 `expires_at`（若已设置），且所属租户处于启用状态。已吊销、已过期或所属租户已停用的虚拟 Key MUST 被拒绝并返回 HTTP `401 Unauthorized`（`type="authentication_error"`、`code="invalid_api_key"`）。虚拟 Key 在本实例经管理接口吊销后，即使处于认证缓存有效期内，后续数据面请求也 MUST 立即失效返回 `401`。

#### Scenario: 已吊销的虚拟 Key 立即被数据面拒绝
- **GIVEN** 一个曾成功调用 `GET /v1/models` 并进入认证缓存的虚拟 Key，管理员随后通过管理接口将其吊销
- **WHEN** 客户端紧接着再次携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 系统 MUST 立即拒绝该请求并返回 HTTP `401`，错误码为 `"invalid_api_key"`，响应头包含 `X-Maas-Trace-Id`

#### Scenario: 已过期的虚拟 Key 被数据面拒绝
- **GIVEN** 一个 `expires_at` 早于或等于当前 UTC 时间的虚拟 Key
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 系统 MUST 返回 HTTP `401`，`error.type` 为 `"authentication_error"` 且 `error.code` 为 `"invalid_api_key"`

#### Scenario: 所属租户已停用的虚拟 Key 被数据面拒绝
- **GIVEN** 一个自身状态为 `active` 但所属租户状态非 `active` 的虚拟 Key
- **WHEN** 客户端携带该虚拟 Key 调用 `GET /v1/models`
- **THEN** 系统 MUST 返回 HTTP `401`，`error.code` 为 `"invalid_api_key"`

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

### Requirement: 虚拟 Key RPM 滑动窗口限流 (GW-04)

`POST /v1/chat/completions` 在虚拟 Key 鉴权通过后、调用上游推理引擎前 MUST 检查当前 60 秒滑动窗口内该虚拟 Key 的请求数。若请求数已达到或超过该 Key 的 `rpm_limit`，系统 SHALL 拒绝请求并返回 HTTP `429 Too Many Requests`，响应头 MUST 包含正整数秒的 `Retry-After` 与 `X-Maas-Trace-Id`，响应体 MUST 为 OpenAI 错误格式（`error.type` 为 `rate_limit_error`，`error.code` 为 `rate_limit_exceeded`），且 MUST NOT 触发上游推理调用。

#### Scenario: 虚拟 Key 超过 RPM 上限返回 429 与 Retry-After

- **GIVEN** 虚拟 Key 已配置 `rpm_limit=10` 且当前 60 秒窗口内已有 10 次成功进入管道的请求
- **WHEN** 客户端在同一 60 秒窗口内携带该虚拟 Key 发起第 11 次 `POST /v1/chat/completions` 请求
- **THEN** 网关直接返回 HTTP `429`，响应头包含大于等于 `1` 的整数 `Retry-After` 与 `X-Maas-Trace-Id`，响应体满足 `error.type == "rate_limit_error"` 且 `error.code == "rate_limit_exceeded"`，且上游推理节点仅收到前 10 次请求

#### Scenario: 60 秒滑动窗口过期后 RPM 配额自动恢复

- **GIVEN** 虚拟 Key 配置 `rpm_limit=2`，且在 `t=0s` 与 `t=10s` 各发起 1 次请求后，于 `t=20s` 发起第 3 次请求被返回 HTTP `429`
- **WHEN** 时间推进至 `t=61s`（最早请求已滑出 60 秒窗口）并再次发起 `POST /v1/chat/completions` 请求
- **THEN** 网关放行该请求并成功返回上游响应（HTTP `200`）

### Requirement: 虚拟 Key TPM 滑动窗口预检与实际用量记账 (GW-04)

`POST /v1/chat/completions` 在调用上游前 MUST 依据请求内容估算输入 Token，并与当前 60 秒窗口内该虚拟 Key 的已消耗 Token 合并校验是否超过 `tpm_limit`；若已超限，系统 SHALL 返回 HTTP `429 Too Many Requests`、`Retry-After` 响应头与 `rate_limit_exceeded` 错误体且 MUST NOT 调用上游。请求完成后，系统 SHALL 按上游返回的实际 `usage.total_tokens` 记入 TPM 窗口；若响应缺失 `usage`，SHALL 按启发式估算值记账。

#### Scenario: 累计实际用量触发后续请求 TPM 限流

- **GIVEN** 虚拟 Key 配置 `tpm_limit=100`，且同一 60 秒窗口内首次 `POST /v1/chat/completions` 请求完成后上游返回 `usage.total_tokens=95`
- **WHEN** 客户端在同一窗口内再次发起预估输入 Token 超过 `5` 的 `POST /v1/chat/completions` 请求
- **THEN** 网关返回 HTTP `429`，包含正整数 `Retry-After` 响应头与 `error.code == "rate_limit_exceeded"`，且不触发第二次上游推理调用

#### Scenario: 单次请求预估输入 Token 超过 TPM 上限被直接拦截

- **GIVEN** 虚拟 Key 配置 `tpm_limit=50` 且当前窗口已消耗 `0` Token
- **WHEN** 客户端发起输入内容预估超过 `50` Token 的 `POST /v1/chat/completions` 请求
- **THEN** 网关在调用上游前直接返回 HTTP `429`、`Retry-After` 响应头与 `rate_limit_exceeded` 错误体，上游不收到任何请求

#### Scenario: 响应缺失 usage 时按启发式估算记入 TPM 窗口

- **GIVEN** 虚拟 Key 配置 `tpm_limit=80`，且上游返回的对话响应中未包含 `usage` 字段
- **WHEN** 客户端完成首次请求后在同一 60 秒窗口内继续发起请求使启发式累计 Token 超过 `80`
- **THEN** 网关依据启发式估算值记入 TPM 窗口并在后续超限请求时返回 HTTP `429` 与 `Retry-After`

#### Scenario: TPM 预检拒绝不消耗 RPM 配额且上游失败不虚耗 TPM 配额

- **GIVEN** 虚拟 Key 配置 `rpm_limit=2` 与 `tpm_limit=50`
- **WHEN** 客户端先发起一次预估输入超过 `50` Token 的请求被 TPM 拦截（429），随后在同窗口发起一次正常小请求但上游返回 HTTP `502`
- **THEN** 被 TPM 拦截的请求不消耗 RPM 配额，上游返回 `502` 的请求不累计 TPM 消耗，同窗口内后续一次正常小请求仍可被放行

### Requirement: 虚拟 Key 限流租户隔离与未配置上限放行 (GW-04)

系统 MUST 按虚拟 Key 维度严格隔离 RPM 与 TPM 滑动窗口计数，单一虚拟 Key 触发限流 MUST NOT 影响同租户或不同租户下的其他虚拟 Key。当虚拟 Key 未配置 `rpm_limit` 或 `tpm_limit`（且未配置全局默认上限）时，系统 SHALL 对该未配置维度不施加限流拦截。

#### Scenario: 不同虚拟 Key 之间的限流计数相互隔离

- **GIVEN** 租户 A 的虚拟 Key A 配置 `rpm_limit=1` 且已触发 HTTP `429`，租户 B 的虚拟 Key B 配置 `rpm_limit=5`
- **WHEN** 客户端使用虚拟 Key B 发起 `POST /v1/chat/completions` 请求
- **THEN** 网关正常放行 Key B 的请求并返回 HTTP `200`，不受 Key A 限流状态影响

#### Scenario: 未配置限流上限的虚拟 Key 正常放行

- **GIVEN** 虚拟 Key 的 `rpm_limit` 与 `tpm_limit` 均为 `null`，且网关未配置全局默认限流上限
- **WHEN** 客户端在 60 秒内连续发起多次 `POST /v1/chat/completions` 请求
- **THEN** 网关均放行请求并正常返回 HTTP `200`，不返回 HTTP `429`

#### Scenario: 鉴权失败的请求不计入限流且优先返回 401

- **GIVEN** 网关已启用限流功能
- **WHEN** 客户端携带无效或已吊销的虚拟 Key 发起 `POST /v1/chat/completions` 请求
- **THEN** 网关在限流检查之前返回 HTTP `401`（`error.code == "invalid_api_key"`），不产生任何限流计数

### Requirement: Distributed Redis Sliding-Window Rate Limiter (GW-04)
The system SHALL provide a Redis-backed distributed sliding-window rate limiter using atomic Lua scripts so multiple gateway instances share exact RPM and TPM limits per virtual key, while automatically falling back to the in-memory limiter when `MAAS_REDIS_URL` is unset in `auto` mode.

#### Scenario: Two gateway instances share RPM limit via Redis
- **GIVEN** two `RedisSlidingWindowRateLimiter` instances connected to the same Redis backend and a virtual key with `rpm_limit=3`
- **WHEN** instance A processes 2 requests and instance B processes 1 request within the same 60-second window, followed by a 4th request to instance B
- **THEN** the first 3 requests succeed and the 4th request is rejected with HTTP `429` (`rate_limit_exceeded`) and a positive `Retry-After` header

#### Scenario: TPM limit is enforced across requests via Redis
- **GIVEN** a virtual key with `tpm_limit=100` backed by Redis
- **WHEN** a completed request records 90 tokens and a subsequent request within the same window estimates 20 tokens
- **THEN** the subsequent request is rejected with HTTP `429` (`rate_limit_exceeded`) and `Retry-After`

#### Scenario: Auto backend falls back to in-memory limiter when Redis URL is empty
- **GIVEN** `MAAS_RATE_LIMIT_BACKEND=auto` and `MAAS_REDIS_URL=""`
- **WHEN** the gateway application starts
- **THEN** it selects `InMemorySlidingWindowRateLimiter` cleanly without requiring a Redis server

### Requirement: Production Deployment Topology and Readiness Probe (NFR Deployment Elasticity)
The system SHALL support switching between All-in-One SQLite/in-memory and production PostgreSQL/Redis topologies via `MAAS_*` environment variables, provide a `/health/ready` readiness probe verifying database connectivity, and ship containerized deployment manifests (`Dockerfile` and `docker-compose.yml`).

#### Scenario: Readiness probe succeeds when database is reachable
- **GIVEN** a running MaaS Gateway connected to its configured database
- **WHEN** a client or container orchestrator calls `GET /health/ready`
- **THEN** the gateway returns HTTP `200` with `{"status": "ready", "database": "ok"}` and `X-Maas-Trace-Id`

#### Scenario: Database engine applies pooling options for PostgreSQL URLs without breaking SQLite
- **GIVEN** `MAAS_DATABASE_URL` is configured with `postgresql+asyncpg://...` and `MAAS_DB_POOL_SIZE=20`
- **WHEN** the async engine factory builds engine kwargs
- **THEN** PostgreSQL pooling parameters (`pool_size`, `max_overflow`, `pool_pre_ping`) are enabled, whereas `sqlite+aiosqlite://` URLs omit incompatible pool kwargs

#### Scenario: Docker Compose manifest defines PostgreSQL, Redis, and Gateway services without hardcoded secrets
- **GIVEN** the repository `docker-compose.yml` and `Dockerfile`
- **WHEN** parsed and validated
- **THEN** `docker-compose.yml` defines `postgres`, `redis`, and `gateway` services with healthchecks and env-based secret injection, and `Dockerfile` runs as a non-root user
