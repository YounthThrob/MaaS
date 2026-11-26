# Design: add-budget-hard-limit

## Context

本设计实现路线图 **2.5 `add-budget-hard-limit`**（PRD `BIL-03` 硬阈值、`GW-05`，依赖 `2.4`）。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `migrations/versions/0004_add_virtual_key_budget.py` | 为 `virtual_keys` 新增 `monthly_budget: Numeric(18, 8) nullable` 与 `budget_action: String(16) default 'alert_only'`。 |
| `src/maas_gateway/modules/gateway/models.py` & `schemas.py` & `service.py` | 扩展 `VirtualKeyORM`、`VirtualKeyCreateRequest`、`AuthContext`（透传成本中心与 Key 的预算配置，避免热路径跨表查询）。 |
| `src/maas_gateway/modules/billing/budget.py` | `BudgetTracker`：按 `(scope, target_id, yyyy-mm)` 维护进程内当月已消耗 `Decimal` 缓存（首次 miss 时从 `BillingRepository` 聚合 `SUM(total_cost)` 加载，每次 `enqueue_usage` 落账时增量累加）。 |
| `src/maas_gateway/modules/billing/service.py` | 新增 `check_budget(auth: AuthContext)`：分别检查成本中心与虚拟 Key 预算；任一配置了 `monthly_budget is not None`、`budget_action == "hard_limit"` 且 `current_spend >= monthly_budget` 时抛出 `BudgetExceededError`（HTTP 402）。 |
| `src/maas_gateway/pipeline/chat.py` | 在鉴权通过后、上游调用前调用 `await billing.check_budget(auth)`。 |

## Decisions

### 决策 1：仅阻断后续请求，不中断在途请求
- 对齐 PRD 验收场景（`¥99.95 + ¥0.10 = ¥100.05`）：在途请求开始时 `99.95 < 100.00` 放行并正常落账，落账后缓存立即更新为 `100.05`，下一次请求预检立即触发 HTTP `402`。
