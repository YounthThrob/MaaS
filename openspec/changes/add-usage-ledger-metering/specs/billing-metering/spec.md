# Spec Delta: billing-metering

## Purpose

为 MaaS Gateway 提供请求级 Token 精确计费、缺失 `usage` 估算降级以及异步旁路 `usage_ledger` 流水持久化能力（BIL-01、BIL-02）。

## ADDED Requirements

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
