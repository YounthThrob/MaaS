# Tasks

## 1. 告警表迁移、配置与 Webhook 投递器

- [ ] 1.1 新增 Alembic 迁移 `migrations/versions/0005_create_budget_alerts.py` 与 `BudgetAlertORM`（唯一约束 `(cost_center_id, billing_period, threshold_pct)`）；在 `core/config.py` 与 `.env.example` 新增 `MAAS_BILLING_ALERT_*` 配置项。
- [ ] 1.2 新建 `src/maas_gateway/modules/billing/alerts.py`，定义 `BudgetAlertNotifier` 协议与 `HttpWebhookNotifier` 实现。

## 2. BillingService 阈值评估、去重与测试

- [ ] 2.1 在 `BillingRepository` 与 `BillingService` 中实现落账后阈值评估、幂等去重插入与异步 Webhook 投递，异常完全隔离。
- [ ] 2.2 编写单元与集成测试 `tests/integration/test_budget_alert_webhook.py`，覆盖 `test_bil03_soft_threshold_80_sends_once_and_deduplicates`、`test_bil03_hard_threshold_100_webhook_failure_does_not_affect_request` 与 `test_bil03_multiple_thresholds_crossed_in_one_charge`。
- [ ] 2.3 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过。
