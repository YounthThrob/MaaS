# Spec Delta: model-router

## Purpose

为 `model-router` 增加基于 `X-Maas-SLA`、`X-Maas-Scene` 与实时 TTFT 统计的多维加权打分排序，并提供控制面路由策略查询与热更新接口（RTR-03 打分、PRD §5.2）。

## ADDED Requirements

### Requirement: SLA 与场景多维加权打分排序 (RTR-03 打分)

Router MUST 使用 `WeightedCandidateScorer` 对通过硬过滤的候选模型计算 `cost_score`、`latency_score`（优先采用近期实际 TTFT，缺省使用 `baseline_ttft_ms`）与 `quality_score`，按 `X-Maas-SLA` 权重矩阵综合排序，并将最高分模型的得分写入 `X-Maas-Route-Reason` 的 `score` 字段。

#### Scenario: low_cost SLA 优先选择综合单价更低的合规模型
- **GIVEN** Registry 中有两个均满足合规且 `active` 的模型：`cheap-model`（单价低、`quality_tier=3`）与 `expensive-model`（单价高、`quality_tier=5`）
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-SLA: low_cost`
- **THEN** Router 选中 `cheap-model`，且 `X-Maas-Route-Reason` 中 `sla="low_cost"` 且包含有效数值 `score`

#### Scenario: high_quality SLA 优先选择高质量模型
- **GIVEN** Registry 中有两个均满足合规且 `active` 的模型：`cheap-model`（`quality_tier=3`）与 `flagship-model`（`quality_tier=5`）
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-SLA: high_quality`
- **THEN** Router 选中 `flagship-model`

#### Scenario: 近期实际 TTFT 恶化时 low_latency SLA 动态降低该模型排序
- **GIVEN** `model-a`（`baseline_ttft_ms=200`）近期实际 TTFT 飙升至 `3000ms`，而 `model-b`（`baseline_ttft_ms=400`）近期实际 TTFT 为 `350ms`
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-SLA: low_latency`
- **THEN** Router 基于实时 TTFT 统计将 `model-b` 排在首位并选中 `model-b`

### Requirement: 控制面路由策略查询与热更新 (PRD §5.2)

系统 SHALL 提供 `GET /admin/v1/policies/routing` 与 `PUT /admin/v1/policies/routing` 端点（受 Admin Master Token 鉴权保护），允许管理员查询与热更新各 SLA 权重矩阵（各维度权重非负且之和大于 0）及虚拟策略组定义；非法权重配置 MUST 返回 HTTP `400`。

#### Scenario: 管理员通过 PUT 热更新 SLA 权重并立即生效
- **GIVEN** 管理员持有有效 Admin Master Token
- **WHEN** 管理员调用 `PUT /admin/v1/policies/routing` 更新 `balanced` 权重配置，随后调用 `GET /admin/v1/policies/routing`
- **THEN** 两次请求均返回 HTTP `200 OK` 与更新后的权重配置，且后续 `auto` 路由立即按新权重排序

#### Scenario: 提交非法权重配置返回 400
- **GIVEN** 管理员持有有效 Admin Master Token
- **WHEN** 管理员调用 `PUT /admin/v1/policies/routing` 提交负权重或全零权重
- **THEN** 网关返回 HTTP `400 Bad Request`（OpenAI 错误格式）且原配置保持不变
