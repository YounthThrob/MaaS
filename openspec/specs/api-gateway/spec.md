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
