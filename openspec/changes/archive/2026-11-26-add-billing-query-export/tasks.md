# Tasks

## 1. Billing 查询与导出 Repository / Service

- [x] 1.1 在 `src/maas_gateway/modules/billing/schemas.py` 中新增 `BillingFilterQuery`、`BillingSummaryItem`、`BillingSummaryResponse`、`BillingLedgerListResponse`。
- [x] 1.2 在 `BillingRepository` 与 `BillingService` 中实现 `get_summary()`、`list_ledger()`（`limit` + `cursor`）与 `export_csv()` / `export_json()`。

## 2. Admin Billing API 与测试

- [x] 2.1 在 `src/maas_gateway/api/deps.py` 新增 `get_billing_service`，新建 `src/maas_gateway/api/admin/billing.py` 实现 `GET /admin/v1/billing/{summary,ledger,export}` 并注册至 `admin_router`。
- [x] 2.2 编写集成测试 `tests/integration/test_admin_billing_api.py`，覆盖 `test_bil04_summary_aggregation_by_dimension_200`、`test_bil04_ledger_cursor_pagination_200`、`test_bil04_export_csv_and_json_200` 与 `test_bil04_unauthorized_returns_401`。
- [x] 2.3 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过。
