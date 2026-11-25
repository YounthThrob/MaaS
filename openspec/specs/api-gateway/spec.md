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
