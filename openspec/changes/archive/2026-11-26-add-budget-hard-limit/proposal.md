# Proposal: 成本中心负责人可以设置预算硬上限，从而在超支时自动阻断后续请求

## Why

作为**成本中心负责人**，我希望为成本中心（月预算）与虚拟 Key（周期预算）设置预算上限与 `hard_limit` 策略，当当前计费周期累计消费达到或超过 `100%` 硬阈值时，后续请求在 API Gateway 预检阶段立即返回 HTTP `402 Payment Required`（`code="budget_exceeded"`）且不调用上游推理引擎，从而避免异常流量导致账单失控。

`1.4` 已在 `cost_centers` 表建有 `monthly_budget` / `budget_action`，`2.4` 已落盘 `usage_ledger` 消费流水。本 Change 落地 **PRD `BIL-03`（硬阈值阻断）、`GW-05`**，路线图编号 **2.5**（依赖 `2.4`）。

## What Changes

- **虚拟 Key 周期预算扩展**：通过 Alembic 迁移为 `virtual_keys` 新增可选 `monthly_budget`（`Numeric(18, 8)`，`NULL` 表示不限）与 `budget_action`（`hard_limit | alert_only`，默认 `alert_only`），同步更新 `/admin/v1/keys` 签发接口与 `AuthContext`。
- **预算消费缓存与预检服务**：
  - `BillingService.check_budget(tenant_id, cost_center_id, key_id)`：检查当前自然月（UTC `YYYY-MM`）内成本中心与虚拟 Key 累计消费（基于 `usage_ledger` 汇总 + 进程内短 TTL / 增量缓存，热路径免重复聚合查库）。
  - 达到 `>= 100%` 且策略为 `hard_limit` 时，抛出 `BudgetExceededError`（HTTP `402`，`type="budget_exceeded_error"`，`code="budget_exceeded"`）。
  - 正在执行中的请求正常完成并落账（不中途截断），下一次请求被 402 阻断。
- **接入 `ChatPipeline` 预检阶段**：在鉴权与限流检查后、上游调用前执行预算预检。

## Capabilities

### New Capabilities
- 无。

### Modified Capabilities
- `billing-metering`: 新增成本中心级与虚拟 Key 级当月累计消费核算与 `100%` 硬阈值阻断检查。
- `api-gateway`: 在数据面请求预检阶段接入预算校验，超限时返回 HTTP `402 budget_exceeded` 且不触发上游调用。

## Out of Scope
- `80%`/`95%`/`100%` 异步 Webhook 告警推送与去重（归属 `2.6 add-budget-alert-webhook`）。
- 账单汇总查询与导出（归属 `2.7 add-billing-query-export`）。

## Impact
- **数据库 Schema**：新增 Alembic 迁移为 `virtual_keys` 添加 `monthly_budget` 与 `budget_action` 列。
- **热路径开销**：进程内按 `(scope, id, period)` 缓存当月已消耗额并在落账时原子增量更新，热路径零 DB 聚合。
