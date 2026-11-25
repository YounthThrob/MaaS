# observability-tracing Specification

## Purpose
提供 MaaS Gateway 全链路追踪标识的基础契约，规范每次请求 32 位十六进制 `trace_id` 的自动生成、上游追踪头透传优先级以及在所有响应头中的统一回写，为后续日志关联与全链路可观测能力提供稳定根标识。

## Requirements

### Requirement: 全局请求 Trace ID 自动生成与响应回写 (OBS-01)

系统 SHALL 在请求未提供有效上游追踪标识时，为每次 HTTP 请求生成全局唯一的 32 位小写十六进制 `trace_id`，并 MUST 在所有响应（包括 2xx 成功响应与 4xx/5xx 错误响应）中写入 `X-Maas-Trace-Id` 响应头。

#### Scenario: 未携带追踪头时自动生成唯一 32 位十六进制 Trace ID
- **GIVEN** 客户端未在请求中携带 `traceparent` 与 `X-Request-Id` 请求头
- **WHEN** 客户端连续发起两次 `GET /health` 请求
- **THEN** 两次响应均包含 `X-Maas-Trace-Id` 响应头，其值均符合 32 位小写十六进制格式 `^[0-9a-f]{32}$`，且两次请求的 `X-Maas-Trace-Id` 互不相同

#### Scenario: 错误响应同样携带 X-Maas-Trace-Id 响应头
- **GIVEN** 客户端未携带追踪请求头
- **WHEN** 客户端请求不存在路径触发 HTTP `404` 或触发 HTTP `500` 内部错误
- **THEN** 网关返回的错误响应仍 MUST 包含符合 `^[0-9a-f]{32}$` 格式的 `X-Maas-Trace-Id` 响应头

### Requirement: 上游追踪头透传与优先级解析 (OBS-01)

系统 SHALL 支持从入站请求的 W3C `traceparent`（格式 `00-<32位十六进制trace-id>-<16位十六进制span-id>-<2位十六进制flags>`）或 `X-Request-Id`（32 位十六进制字符串，支持可选连字符的 UUID 去除连字符后标准化为 32 位小写十六进制）中提取 `trace_id`；当两者均有效时 MUST 优先采用 `traceparent`，当请求头格式非法或全零时 MUST 安全回退为新生成的 `trace_id`。

#### Scenario: 合法 W3C traceparent 透传 trace_id
- **GIVEN** 客户端在请求头中携带合法的 `traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01`
- **WHEN** 客户端发起 `GET /health` 请求
- **THEN** 响应头 `X-Maas-Trace-Id` 的值为 `4bf92f3577b34da6a3ce929d0e0e4736`

#### Scenario: 合法 32 位十六进制 X-Request-Id 透传并标准化为小写
- **GIVEN** 客户端未携带 `traceparent`，但携带 `X-Request-Id: A1B2C3D4E5F60718293A4B5C6D7E8F90`
- **WHEN** 客户端发起 `GET /health` 请求
- **THEN** 响应头 `X-Maas-Trace-Id` 的值为 `a1b2c3d4e5f60718293a4b5c6d7e8f90`

#### Scenario: traceparent 与 X-Request-Id 同时有效时优先使用 traceparent
- **GIVEN** 客户端同时携带合法的 `traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01` 与合法的 `X-Request-Id: a1b2c3d4e5f60718293a4b5c6d7e8f90`
- **WHEN** 客户端发起 `GET /health` 请求
- **THEN** 响应头 `X-Maas-Trace-Id` 采用 `traceparent` 中的值 `4bf92f3577b34da6a3ce929d0e0e4736`

#### Scenario: 非法或全零追踪头安全回退为新生成 Trace ID
- **GIVEN** 客户端携带格式非法的 `traceparent: malformed`、全零 `traceparent: 00-00000000000000000000000000000000-00f067aa0ba902b7-01` 或非 32 位十六进制的 `X-Request-Id: req-not-hex`
- **WHEN** 客户端发起 `GET /health` 请求
- **THEN** 网关不将非法值或全零值透传，而是自动生成新的有效非全零 32 位小写十六进制 `trace_id` 写入 `X-Maas-Trace-Id` 并返回 HTTP `200 OK`
