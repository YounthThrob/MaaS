# Proposal: 财务管理员可以获得每次请求的 Token 计量流水，从而按租户和成本中心精确核算成本

## Why

作为**财务管理员**，我希望网关对每次完成的对话请求（含非流式与 SSE 流式）精确计算 Token 费用并异步落盘至 `usage_ledger` 流水表，当上游未返回 `usage`（如客户端中途断连或旧版引擎）时自动降级为启发式估算并标记 `is_estimated=true`，从而为后续预算硬阻断、软阈值告警与财务对账导出提供权威账本基础。

Phase 1 已在 `model_registry` 维护了 `Decimal` 精度的 `input_price_per_1m` / `output_price_per_1m` 与 `currency`，并在 `ChatPipeline` 中获取/估算了流式 `StreamUsageSummary`，但尚未建立 `billing-metering` 模块与 `usage_ledger` 持久化流水。本 Change 落地 **PRD `BIL-01`、`BIL-02`**，路线图编号 **2.4**（依赖 `1.6`、`1.7`）。

## What Changes

- **新建 `billing-metering` 模块（`src/maas_gateway/modules/billing/`）**：
  - ORM 模型与 Alembic 迁移：新增 `usage_ledger` 表（主键 `led_<uuid>`，`trace_id`、`tenant_id`、`cost_center_id`、`key_id`、`model_id`、`prompt_tokens`、`completion_tokens`、`total_tokens`、`input_cost`、`output_cost`、`total_cost` 使用 `Numeric(18, 8)`、`currency`、`is_estimated`、`created_at`）。
  - 精确费用计算器：纯 `Decimal` 计算 `input_cost = (Decimal(prompt_tokens) / Decimal(1_000_000)) * input_price_per_1m`（保留 8 位小数，ROUND_HALF_UP），严禁 `float`。
  - 异步旁路落账引擎（`BillingService`）：提供 `enqueue_usage(...)` 将计量事件投递至后台异步任务/队列落库，并支持优雅停机 `flush()`；任何落账异常仅记录结构化日志，MUST NOT 影响主请求返回。
- **接入 `ChatPipeline` 与 `lifespan`**：
  - 非流式与 SSE 流式完成后，向 `BillingService` 异步提交计量事件（上游缺失 `usage` 时自动采用估算值并设置 `is_estimated=True`）。

## Capabilities

### New Capabilities
- `billing-metering`: 提供基于 `Decimal` 的精确 Token 计费、缺失 `usage` 估算降级以及异步旁路 `usage_ledger` 流水落盘能力。

### Modified Capabilities
- 无。

## Out of Scope
- 预算硬上限 402 阻断（归属 `2.5 add-budget-hard-limit`）。
- 预算软阈值 Webhook 告警（归属 `2.6 add-budget-alert-webhook`）。
- 账单汇总查询与 CSV/JSON 导出 API（归属 `2.7 add-billing-query-export`）。

## Impact
- **数据库 Schema**：新增 Alembic 迁移创建 `usage_ledger` 表（兼容 SQLite 与 PostgreSQL）。
- **热路径开销**：落账为纯内存异步旁路入队，主请求延迟增量 < 0.1 ms。
- **新增依赖**：无。
