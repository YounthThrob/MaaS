# Design: add-usage-ledger-metering

## Context

本设计实现路线图 **2.4 `add-usage-ledger-metering`**（PRD `BIL-01`、`BIL-02`），遵守 `AGENTS.md` §5.2（异步旁路）、§5.6（`Decimal` + `Numeric(18, 8)` + `led_` 前缀 + SQLite/PostgreSQL 兼容）。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `migrations/versions/0003_create_usage_ledger.py` | Alembic 迁移创建 `usage_ledger` 表及索引 `(tenant_id, created_at)`、`(cost_center_id, created_at)`、`(trace_id)`。 |
| `src/maas_gateway/modules/billing/models.py` | `UsageLedgerORM`（主键 `led_` + uuid4 hex，`Numeric(18, 8)` 金额列）。 |
| `src/maas_gateway/modules/billing/schemas.py` | `UsageRecordInput`、`UsageLedgerEntry` 及纯 `Decimal` 计费函数 `calculate_token_cost(...)`。 |
| `src/maas_gateway/modules/billing/repository.py` | `BillingRepository.insert_ledger(entry)`（仅本模块使用）。 |
| `src/maas_gateway/modules/billing/service.py` | `BillingService`：维护异步 `asyncio.Queue` + 后台 worker 消费落账，提供 `enqueue_usage()`、`start()`、`stop()`（排空队列）与 `flush()`（测试辅助）。 |
| `src/maas_gateway/pipeline/chat.py` & `main.py` | 在 `lifespan` 启动/排空 `BillingService`；在 `ChatPipeline` 非流式完成与流式 `finally` 中调用 `billing.enqueue_usage(...)`。 |

## Decisions

### 决策 1：异步旁路隔离与停机排空
- `enqueue_usage()` 使用 `put_nowait` 投递事件，若队列满或 worker 写库报错，仅记录 `billing_ledger_write_failed` 错误日志，绝不向主请求抛出异常。
- 网关停机（`lifespan` `finally`）调用 `await billing_service.stop()` 排空内存队列后退出，避免正常停机丢账。

### 决策 2：精确 Decimal 计费
- `COST_QUANT = Decimal("0.00000001")`，统一使用 `ROUND_HALF_UP` 计算 `input_cost`、`output_cost` 与 `total_cost = input_cost + output_cost`。
