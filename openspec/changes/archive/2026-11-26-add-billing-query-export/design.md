# Design: add-billing-query-export

## Context

本设计实现路线图 **2.7 `add-billing-query-export`**（PRD `BIL-04`、§5.2，依赖 `2.4`）。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `src/maas_gateway/modules/billing/schemas.py` | 新增 `BillingFilterQuery`、`BillingSummaryItem`、`BillingSummaryResponse`、`BillingLedgerListResponse`。 |
| `src/maas_gateway/modules/billing/repository.py` | 新增 `aggregate_summary(...)`（SQL `SUM` + `COUNT` + `GROUP BY`）、`list_ledger_paginated(...)`（`limit` + `cursor`）与 `iter_ledger_for_export(...)`；所有过滤在 repository 层显式绑定参数。 |
| `src/maas_gateway/modules/billing/service.py` | 暴露 `get_summary()`、`list_ledger()`、`export_csv()`、`export_json()`。 |
| `src/maas_gateway/api/deps.py` | 新增 `get_billing_service(request)` 依赖。 |
| `src/maas_gateway/api/admin/billing.py` | 新增 `/admin/v1/billing/{summary,ledger,export}` 路由并挂载到 `admin_router`，路由函数零业务逻辑。 |

## Decisions

### 决策 1：SQLite 与 PostgreSQL 聚合 Decimal 兼容
- SQLite `SUM(Numeric)` 可能返回 `float`/`int`/`Decimal`，在 repository 层统一经 `Decimal(str(val)).quantize(COST_QUANT)` 规范化，保证跨数据库输出完全一致的 8 位小数字符串。
