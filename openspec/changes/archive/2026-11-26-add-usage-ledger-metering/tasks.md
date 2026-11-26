# Tasks

## 1. 数据库迁移、ORM 与 Decimal 计费模型

- [x] 1.1 新增 Alembic 迁移 `migrations/versions/0003_create_usage_ledger.py` 与 `src/maas_gateway/modules/billing/models.py`（`UsageLedgerORM`，`Numeric(18, 8)` 金额列，兼容 SQLite/PostgreSQL）。
- [x] 1.2 新建 `src/maas_gateway/modules/billing/schemas.py`，实现 `UsageRecordInput`、`UsageLedgerEntry` 与纯 `Decimal` 计费函数 `calculate_token_cost()`。
- [x] 1.3 编写单元测试 `tests/unit/test_billing_cost_calculation.py`，覆盖 `test_bil01_decimal_cost_precision` 与 `test_bil01_zero_price_private_gpu_cost`。

## 2. 异步旁路 BillingService 与 Pipeline 集成

- [x] 2.1 新建 `src/maas_gateway/modules/billing/repository.py` 与 `src/maas_gateway/modules/billing/service.py`（`asyncio.Queue` 后台 worker、`enqueue_usage()`、`start()`、`stop()`、`flush()`，异常隔离不向上抛）。
- [x] 2.2 在 `src/maas_gateway/pipeline/chat.py` 与 `src/maas_gateway/main.py` 中接入 `BillingService`（非流式与流式均触发异步落账，缺失 `usage` 时标记 `is_estimated=True`）。
- [x] 2.3 编写集成测试 `tests/integration/test_usage_ledger_metering.py`，覆盖 `test_bil01_non_streaming_records_exact_ledger`、`test_bil02_streaming_missing_usage_records_estimated_ledger` 与 `test_bil01_billing_db_error_does_not_fail_chat_request`。

## 3. 全量质量门禁

- [x] 3.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过。
