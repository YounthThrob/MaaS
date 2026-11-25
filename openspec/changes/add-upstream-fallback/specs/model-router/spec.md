# Spec Delta: model-router

## Purpose

为 `model-router` 与对话管道增加上游故障自动 Fallback 能力（RTR-03 Fallback），在首选模型超时、连接失败、返回 `5xx` 或 `429` 时自动切换至同等合规等级的下一候选模型。

## ADDED Requirements

### Requirement: 上游故障自动 Fallback 与同合规等级保障 (RTR-03 Fallback)

当首选候选模型调用发生可重试故障（上游 `5xx`、`429`、超时或连接错误）时，系统 MUST 按 `RouteDecision.candidates` 顺序自动切换至下一个满足同等合规等级的候选模型（最多重试 `MAAS_ROUTER_MAX_FALLBACK_RETRIES` 次，默认 `2` 次）；切换成功时响应头 MUST 设置 `X-Maas-Fallback-Used: true` 与 `X-Maas-Model-Used` 为最终模型，并记录 `fallback_attempts`；若全部候选耗尽则返回最后一次上游错误。

#### Scenario: 首选模型超时自动 Fallback 至次选合规模型
- **GIVEN** 候选列表按排序为 `[model-a, model-b]`（均满足 `L3_CONFIDENTIAL`），且 `model-a` 响应超时、`model-b` 返回 HTTP `200 OK`
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-Compliance: L3_CONFIDENTIAL`
- **THEN** 系统自动切换至 `model-b` 并返回 HTTP `200 OK`，响应头包含 `X-Maas-Model-Used: model-b`、`X-Maas-Fallback-Used: true`，且 `fallback_attempts` 记录 `model-a` 的超时失败原因

#### Scenario: 上游 400 参数错误不触发 Fallback
- **GIVEN** 候选列表为 `[model-a, model-b]`，且 `model-a` 返回 HTTP `400 Bad Request`
- **WHEN** 客户端发起 `model="auto"` 对话请求
- **THEN** 网关直接返回 HTTP `400`（`upstream_bad_request`），不尝试调用 `model-b`

#### Scenario: 全部候选均失败时返回最后一次上游错误
- **GIVEN** 候选列表为 `[model-a, model-b]`，两者均返回 HTTP `503` 或超时，且重试上限为 `2`
- **WHEN** 客户端发起 `model="auto"` 对话请求
- **THEN** 网关依次尝试 `model-a`、`model-b` 后返回 HTTP `502` 或 `504`（OpenAI 错误格式）

#### Scenario: SSE 流式请求在首包建立前支持自动 Fallback
- **GIVEN** 候选列表为 `[model-a, model-b]`，且 `model-a` 在建连阶段返回 HTTP `503`，`model-b` 正常返回 SSE 流
- **WHEN** 客户端发起 `model="auto"` 且 `stream=true` 的请求
- **THEN** 网关自动切换至 `model-b` 建立流并返回 HTTP `200` SSE 响应，响应头包含 `X-Maas-Model-Used: model-b` 与 `X-Maas-Fallback-Used: true`
