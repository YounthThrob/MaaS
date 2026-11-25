# Spec Delta

## Purpose

定义 MaaS Gateway 数据面虚拟 Key 认证、凭证生命周期校验、缓存失效与日志脱敏行为，确保所有数据面接口的调用方身份可信且符合多租户隔离与低延迟要求。

## ADDED Requirements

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
