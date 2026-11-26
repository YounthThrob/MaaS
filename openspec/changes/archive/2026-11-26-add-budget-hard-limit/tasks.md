# Tasks

## 1. 虚拟 Key 预算 Schema 与迁移

- [x] 1.1 新增 Alembic 迁移 `migrations/versions/0004_add_virtual_key_budget.py`，为 `virtual_keys` 新增 `monthly_budget`（`Numeric(18, 8)`）与 `budget_action`（默认 `alert_only`）；更新 `VirtualKeyORM`、`VirtualKeyCreateRequest`、`AuthContext`（携带成本中心与 Key 级预算配置）。

## 2. 预算消费缓存与预检阻断

- [x] 2.1 在 `src/maas_gateway/modules/billing/repository.py` 新增按周期汇总消费查询（`sum_spend_for_cost_center` / `sum_spend_for_key`）；新建 `src/maas_gateway/modules/billing/budget.py` 实现 `BudgetTracker` 进程内增量缓存。
- [x] 2.2 在 `BillingService` 中新增 `check_budget(auth)`，落账时同步更新 `BudgetTracker`；在 `ChatPipeline` 预检阶段接入 `check_budget(auth)`。
- [x] 2.3 编写单元测试 `tests/unit/test_billing_budget_limit.py` 与集成测试 `tests/integration/test_budget_hard_limit_api.py`，覆盖 `test_bil03_cost_center_hard_limit_blocks_next_request_with_402`、`test_bil03_alert_only_does_not_block` 与 `test_bil03_virtual_key_hard_limit_returns_402`。

## 3. 全量质量门禁

- [x] 3.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过。
