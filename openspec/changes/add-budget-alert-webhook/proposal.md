# Proposal: 成本中心负责人可以在预算达到软阈值时收到告警，从而提前干预避免超支

## Why

作为**成本中心负责人**，我希望在成本中心当月累计消费达到软阈值（默认 `80%`、`95%`）或硬阈值（`100%`）时，网关自动异步推送预算告警 Webhook（支持通用 HTTP JSON、飞书/钉钉/企微 Webhook），并在同一计费周期内按 `(cost_center_id, billing_period, threshold_pct)` 严格去重防告警风暴，从而提前介入调优预算或排查异常调用。

`2.4` 与 `2.5` 已完成落账流水与 `100%` 硬阻断，但尚未建立 `budget_alerts` 持久化去重表与异步 Webhook 推送机制。本 Change 落地 **PRD `BIL-03`（软阈值告警与去重）**，路线图编号 **2.6**（依赖 `2.4`、`2.5`）。

## What Changes

- **`budget_alerts` 表与 Alembic 迁移**：主键 `alt_<uuid>`，字段 `cost_center_id`、`billing_period`（`YYYY-MM`）、`threshold_pct`（`80 | 95 | 100`）、`spend_snapshot`（`Numeric(18, 8)`）、`delivery_status`（`sent | failed | skipped`）、`sent_at`，加唯一约束 `(cost_center_id, billing_period, threshold_pct)` 实现幂等去重。
- **可插拔 Webhook 投递器（`BudgetAlertNotifier`）**：复用共享 `httpx.AsyncClient`，异步旁路发送告警 JSON（支持可配置 `MAAS_BILLING_ALERT_WEBHOOK_URL`、`MAAS_BILLING_ALERT_THRESHOLDS` 默认 `[80, 95, 100]` 与超时配置）；投递失败记录 `delivery_status="failed"` 与结构化日志，MUST NOT 影响主请求或阻塞落账队列。

## Capabilities

### New Capabilities
- 无。

### Modified Capabilities
- `billing-metering`: 新增基于 `budget_alerts` 唯一约束去重的异步预算软/硬阈值 Webhook 告警能力。

## Out of Scope
- 邮件/短信通道及多级审批流。

## Impact
- **数据库 Schema**：新增 Alembic 迁移创建 `budget_alerts` 表。
- **热路径开销**：告警检测与投递全部在 `BillingService` 后台异步 worker 中执行，热路径零增量。
