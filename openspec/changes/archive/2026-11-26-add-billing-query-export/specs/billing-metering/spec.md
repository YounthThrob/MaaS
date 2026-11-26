# Spec Delta: billing-metering

## Purpose

为 `billing-metering` 提供多维度账单汇总查询、流水分页查询与 CSV/JSON 导出控制面 API（BIL-04、PRD §5.2）。

## ADDED Requirements

### Requirement: 多维账单聚合汇总查询 (BIL-04, PRD §5.2)

系统 SHALL 提供 `GET /admin/v1/billing/summary`（需有效 Admin Master Token 鉴权），支持按 `start_time`、`end_time`、`tenant_id`、`cost_center_id`、`model_id` 过滤并按 `group_by`（`tenant | cost_center | model`）聚合返回 `request_count`、`prompt_tokens`、`completion_tokens`、`total_tokens` 与精确 `Decimal` 字符串格式的 `total_cost`、`currency`。

#### Scenario: 按租户与成本中心维度聚合查询账单汇总
- **GIVEN** `usage_ledger` 中存在多个租户、成本中心与模型的计量流水
- **WHEN** 财务管理员调用 `GET /admin/v1/billing/summary?tenant_id=ten_a&group_by=model`
- **THEN** 返回 HTTP `200 OK`，仅聚合 `ten_a` 的数据且 `total_cost` 精确等于对应流水 `Decimal` 之和

### Requirement: 计量流水分页查询与 CSV/JSON 账单导出 (BIL-04, PRD §5.2)

系统 SHALL 提供 `GET /admin/v1/billing/ledger`（支持 `limit` + `cursor` 分页与多维过滤）与 `GET /admin/v1/billing/export?format=csv|json`（导出匹配过滤条件的流水，CSV 携带表头与 `Content-Disposition: attachment`）；非法 `format` 返回 HTTP `400`，未授权返回 HTTP `401`。

#### Scenario: 分页检索计量流水与导出 CSV 账单
- **GIVEN** `usage_ledger` 中有 5 条符合条件的流水记录
- **WHEN** 管理员先以 `limit=2` 调用 `GET /admin/v1/billing/ledger` 翻页，再调用 `GET /admin/v1/billing/export?format=csv`
- **THEN** 分页返回完整 5 条不重复记录；CSV 导出返回 HTTP `200 OK`、`Content-Type: text/csv; charset=utf-8`，包含表头行与 5 条数据行
