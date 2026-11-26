# billing-metering Specification

## Purpose
为 MaaS Gateway 提供请求级 Token 精确计费、缺失 `usage` 估算降级以及异步旁路 `usage_ledger` 流水持久化能力（BIL-01、BIL-02）。

## Requirements

### Requirement: 精确 Token 计量与 Decimal 费用落盘 (BIL-01)

每次完成的对话请求 MUST 以异步旁路方式向 `usage_ledger` 写入一条计量流水（含 `id` 前缀 `led_`、`trace_id`、`tenant_id`、`cost_center_id`、`key_id`、`model_id`、`prompt_tokens`、`completion_tokens`、`total_tokens`、`input_cost`、`output_cost`、`total_cost`、`currency`、`is_estimated`、`created_at`）；费用计算 MUST 全程使用 `Decimal`（精度 8 位小数），且落账失败 MUST NOT 影响主请求返回。

#### Scenario: 非流式请求完成并精确落盘计量流水
- **GIVEN** 模型单价为输入 `10.00 / 1M`、输出 `20.00 / 1M`（`CNY`），上游返回 `prompt_tokens=1000`、`completion_tokens=500`
- **WHEN** 客户端完成一次非流式 `/v1/chat/completions` 请求
- **THEN** 主请求正常返回 HTTP `200`，且 `usage_ledger` 异步写入流水：`input_cost=Decimal("0.01000000")`、`output_cost=Decimal("0.01000000")`、`total_cost=Decimal("0.02000000")`、`is_estimated=false`

#### Scenario: 异步落账异常不影响主请求返回
- **GIVEN** `BillingRepository.insert_ledger` 抛出数据库异常
- **WHEN** 客户端发起对话请求且上游正常返回
- **THEN** 客户端仍收到 HTTP `200 OK` 完整响应，后台记录结构化错误日志

### Requirement: 上游缺失 usage 时启发式估算并标记 (BIL-02)

当上游非流式或 SSE 流式响应未返回 `usage`（例如客户端中途断连或上游引擎未上报）时，系统 SHALL 使用本地启发式估算 `prompt_tokens` 与 `completion_tokens`，落盘至 `usage_ledger` 并标记 `is_estimated=true`。

#### Scenario: 流式请求缺失 usage 时估算落盘并标记 is_estimated=true
- **GIVEN** 上游 SSE 流未包含 `usage` 字段（或客户端中途断连）
- **WHEN** 流式请求结束
- **THEN** `usage_ledger` 写入估算后的 `prompt_tokens`、`completion_tokens`、`total_tokens` 与对应 `Decimal` 费用，且 `is_estimated=true`

### Requirement: 成本中心与虚拟 Key 预算硬上限阻断 (BIL-03, GW-05)

当成本中心或虚拟 Key 配置了 `monthly_budget` 且 `budget_action="hard_limit"` 时，网关在数据面请求预检阶段 MUST 校验当前 UTC 自然月累计消费；若已消耗金额 `>= monthly_budget`，MUST 直接拒绝请求并返回 HTTP `402`（OpenAI 错误格式，`type="budget_exceeded_error"`，`code="budget_exceeded"`），不调用上游推理引擎；在途请求正常完成并落账，仅阻断后续请求。

#### Scenario: 成本中心超额后在途请求正常完成，下一次请求返回 402
- **GIVEN** 成本中心 `cc-rd` 月预算为 `100.00 CNY`、策略为 `hard_limit`，当前已消耗 `99.95 CNY`
- **WHEN** 第 1 次请求消耗 `0.10 CNY` 使累计达到 `100.05 CNY`，随后发起第 2 次请求
- **THEN** 第 1 次请求正常返回 HTTP `200` 并落账；第 2 次请求在网关预检阶段返回 HTTP `402`（`code="budget_exceeded"`）且不调用上游

#### Scenario: 策略为 alert_only 时超额不阻断请求
- **GIVEN** 成本中心月预算为 `10.00 CNY`、策略为 `alert_only`，当前已消耗 `12.00 CNY`
- **WHEN** 客户端发起对话请求
- **THEN** 网关放行请求并正常返回 HTTP `200`

#### Scenario: 虚拟 Key 级硬预算超限时返回 402
- **GIVEN** 虚拟 Key 自身设置 `monthly_budget=5.00 CNY`、`budget_action="hard_limit"`，当前已消耗 `5.00 CNY`（所属成本中心仍有余额）
- **WHEN** 客户端使用该虚拟 Key 发起对话请求
- **THEN** 网关返回 HTTP `402`（`code="budget_exceeded"`）

### Requirement: 预算阈值异步 Webhook 告警与防风暴去重 (BIL-03)

当成本中心当月累计消费达到配置阈值（默认 `80%`、`95%`、`100%`）时，系统 SHALL 异步推送告警 Webhook 并在 `budget_alerts` 表记录（主键前缀 `alt_`）；同一 `(cost_center_id, billing_period, threshold_pct)` 在同一自然月内 MUST 仅发送一次告警；Webhook 推送超时或失败 MUST NOT 影响主请求。

#### Scenario: 累计消费达到 80% 软阈值时发送一次 Webhook 且重复请求不再重发
- **GIVEN** 成本中心月预算为 `100.00 CNY`，已配置 Webhook URL 与阈值 `[80, 95, 100]`
- **WHEN** 第 1 次落账使累计消费达到 `82.00 CNY`，随后第 2 次落账使累计消费达到 `85.00 CNY`
- **THEN** 系统仅触发 1 次 `threshold_pct=80` 的 Webhook 推送，`budget_alerts` 中存在 1 条 `delivery_status="sent"` 记录

#### Scenario: 跨过 100% 硬阈值时推送 100% 告警且 Webhook 失败不影响主请求
- **GIVEN** Webhook 上游返回 HTTP `500` 或超时，成本中心当前累计 `99.95 CNY`（预算 `100.00 CNY`）
- **WHEN** 本次请求落账 `0.10 CNY` 使累计达到 `100.05 CNY`
- **THEN** 主请求仍返回 HTTP `200`，`budget_alerts` 记录 `threshold_pct=100` 且 `delivery_status="failed"`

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
