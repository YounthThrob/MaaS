# Proposal: 财务管理员可以按维度查询并导出账单，从而完成内部结算

## Why

作为**财务管理员**，我希望通过控制面 API 按时间范围、租户、成本中心与模型维度聚合查询 Token 用量与费用，分页检索 `usage_ledger` 明细流水，并一键导出标准 CSV 或 JSON 格式账单，从而直接导入企业财务系统完成按月内部成本分摊与结算。

`2.4` 已落盘 `usage_ledger` 流水，但尚未提供控制面查询与导出接口。本 Change 落地 **PRD `BIL-04` 与 §5.2 Billing 控制面端点**，路线图编号 **2.7**（依赖 `2.4`）。

## What Changes

- **账单聚合汇总 API**：新增 `GET /admin/v1/billing/summary`（支持 `start_time`、`end_time`、`tenant_id`、`cost_center_id`、`model_id`、`group_by=tenant|cost_center|model` 过滤与聚合，金额以字符串化 `Decimal` 返回，零浮点误差）。
- **计量流水明细分页 API**：新增 `GET /admin/v1/billing/ledger`（支持上述过滤条件与 `limit` + `cursor` 分页，遵循 AGENTS.md §7）。
- **账单导出 API**：新增 `GET /admin/v1/billing/export?format=csv|json`（支持过滤条件，CSV 返回 `text/csv; charset=utf-8` 附带 `Content-Disposition: attachment` 与标准表头；JSON 返回结构化列表）。
- 所有端点统一受 `require_admin`（或控制面 Admin Master Token）鉴权保护并携带 `X-Maas-Trace-Id`。

## Capabilities

### New Capabilities
- 无。

### Modified Capabilities
- `billing-metering`: 新增账单多维聚合查询、明细游标分页查询与 CSV/JSON 账单导出控制面 API。

## Out of Scope
- 在线支付与发票开具系统。

## Impact
- **对外 API**：新增 `GET /admin/v1/billing/summary`、`GET /admin/v1/billing/ledger`、`GET /admin/v1/billing/export`。
- **数据库 Schema**：无（直接复用 `2.4` 的 `usage_ledger` 表及索引）。
