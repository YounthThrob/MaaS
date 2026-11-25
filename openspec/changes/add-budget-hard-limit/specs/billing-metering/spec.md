# Spec Delta: billing-metering

## Purpose

为 `billing-metering` 增加成本中心与虚拟 Key 级预算硬上限检查，在累计消费达到 `100%` 且策略为 `hard_limit` 时阻断后续请求（BIL-03 硬阈值、GW-05）。

## ADDED Requirements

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
