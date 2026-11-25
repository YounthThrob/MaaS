# api-gateway Specification (Delta)

## Purpose

为 MaaS Gateway 数据面提供虚拟 Key 级别的 RPM（每分钟请求数）与 TPM（每分钟 Token 数）滑动窗口限流能力，在鉴权后、调用上游前拦截超限流量并返回标准 HTTP 429 与 `Retry-After` 响应头，防止单一调用方耗尽共享推理资源。

## ADDED Requirements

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
