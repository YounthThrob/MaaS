# Design: add-budget-alert-webhook

## Context

本设计实现路线图 **2.6 `add-budget-alert-webhook`**（PRD `BIL-03` 软阈值，依赖 `2.4`、`2.5`）。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `migrations/versions/0005_create_budget_alerts.py` | 创建 `budget_alerts` 表与唯一约束 `uq_budget_alert_period_threshold(cost_center_id, billing_period, threshold_pct)`。 |
| `src/maas_gateway/core/config.py` & `.env.example` | 新增 `billing_alert_webhook_url: str = ""`、`billing_alert_thresholds: list[int] = [80, 95, 100]`、`billing_alert_timeout_seconds: float = 5.0`。 |
| `src/maas_gateway/modules/billing/models.py` | 新增 `BudgetAlertORM`（主键 `alt_<uuid>`）。 |
| `src/maas_gateway/modules/billing/alerts.py` | 定义 `BudgetAlertNotifier(Protocol)` 与 `HttpWebhookNotifier`（基于共享 `httpx.AsyncClient` 发送脱敏 JSON 负载，捕获 `httpx.HTTPError` 返回失败状态不抛异常）。 |
| `src/maas_gateway/modules/billing/repository.py` & `service.py` | 在后台落账后评估触发阈值，尝试插入 `budget_alerts`（唯一冲突即跳过防风暴），发送 Webhook 并更新 `delivery_status`。 |

## Decisions

### 决策 1：数据库唯一约束兜底去重
- 借助 `UNIQUE(cost_center_id, billing_period, threshold_pct)`（SQLite 与 PostgreSQL 均支持），即使进程重启或并发写入，同一成本中心同一自然月同一阈值也只会触发一次告警。
