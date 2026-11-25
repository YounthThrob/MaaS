# Spec Delta: billing-metering

## Purpose

为 `billing-metering` 增加预算软/硬阈值异步 Webhook 告警与周期内去重能力（BIL-03）。

## ADDED Requirements

### Requirement: 预算阈值异步 Webhook 告警与防风暴去重 (BIL-03)

当成本中心当月累计消费达到配置阈值（默认 `80%`、`95%`、`100%`）时，系统 SHALL 异步推送告警 Webhook 并在 `budget_alerts` 表记录（主键前缀 `alt_`）；同一 `(cost_center_id, billing_period, threshold_pct)` 在同一自然月内 MUST 仅发送一次告警；Webhook 推送超时或失败 MUST NOT 影响主请求。

#### Scenario: 累计消费达到 80% 软阈值时发送一次 Webhook 且重复请求不再重发
- **GIVEN** 成本中心月预算为 `100.00 CNY`，已配置 Webhook URL 与阈值 `[80, 95, 100]`
- **WHEN** 第 1 次落账使累计消费达到 `82.00 CNY`，随后第 2 次落账使累计消费达到 `85.00 CNY`
- **THEN** 系统仅触发 1 次 `threshold_pct=80` 的 Webhook 推送，`budget_alerts` 中存在 1 条 `delivery_status="sent"` 记录

#### Scenario: 跨过 100% 硬阈值时推送 100% 告警且 Webhook 失败不影响主请求
- **GIVEN** Webhook 上游返回 HTTP `500` 或超时，成本中心当前累计 `99.95 CNY`（预算 `100.00 CNY`）
- **WHEN** 本次请求落账 `0.10 CNY` 使累计达到 `100.05 CNY`
- **THEN** 主请求仍返回 HTTP `200`，`budget_alerts` 记录 `threshold_pct=100` 且 `delivery_status="failed"`
