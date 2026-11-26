# Proposal: 业务开发者可以通过 `X-Maas-SLA` / `X-Maas-Scene` 声明偏好，从而在成本、延迟、质量间自动获得最优模型

## Why

作为**业务开发者**，我希望在 `model="auto"`（或虚拟策略组）调用时通过 `X-Maas-SLA`（`low_latency | balanced | high_quality | low_cost`）与 `X-Maas-Scene`（`chat | coding | rag | summarization | extraction`）声明诉求，让网关对通过硬过滤的候选模型综合成本、近期实际 TTFT 延迟与质量分进行加权打分排序，从而在不同业务场景下自动选出性价比或体验最优的模型，无需硬编码 `model_id`。

`2.1 add-compliance-aware-routing` 已完成硬过滤与 `CandidateScorer` 协议预留（默认仅按 `quality_tier DESC` 静态排序）。本 Change 落地 **PRD `RTR-03`（加权打分阶段）** 及控制面路由权重查询/更新能力（`GET/PUT /admin/v1/policies/routing`，PRD §5.2），路线图编号 **2.2**（依赖 `2.1`）。

## What Changes

- **多维加权打分器（`WeightedCandidateScorer`）**：实现 `2.1` 预留的 `CandidateScorer` 协议，对候选模型归一化计算 `cost_score`（基于 `input_price_per_1m` + `output_price_per_1m`）、`latency_score`（结合滑动窗口近期实际 TTFT 与 `baseline_ttft_ms`）与 `quality_score`（基于 `quality_tier` 及场景加权），按 `X-Maas-SLA` 权重矩阵综合排序。
- **实时 TTFT 滑动统计器（`LatencyTracker`）**：进程内轻量维护每个 `model_id` 近期成功请求的 EWMA / 滑动窗口 TTFT（ms），无样本时平滑回退到 `model.baseline_ttft_ms`。
- **路由策略控制面 API（PRD §5.2）**：新增 `GET /admin/v1/policies/routing` 与 `PUT /admin/v1/policies/routing`（受 `require_admin` 保护），支持查询与热更新各 SLA 权重配置及虚拟策略组规则。
- **`X-Maas-Route-Reason` 补充打分详情**：在 `RouteReason` 中写入选中模型的综合得分 `score`（保留 2–4 位小数）与生效 `sla` 策略。

## Capabilities

### New Capabilities
- 无（扩展既有 `model-router` 能力）。

### Modified Capabilities
- `model-router`: 将候选排序升级为基于 SLA 权重、场景偏好与实时 TTFT 的多维加权打分，并暴露 `/admin/v1/policies/routing` 控制面配置接口。

## Out of Scope
- 上游故障后的自动 Fallback 重试链路（归属 `2.3 add-upstream-fallback`）。
- 跨多实例共享实时 TTFT 统计（Phase 3 Redis 生产化范围）。

## Impact
- **对外 API**：新增 `GET/PUT /admin/v1/policies/routing`；`X-Maas-Route-Reason` 新增 `score` 字段。
- **数据库 Schema**：无（Phase 2 路由权重支持内存热更新与配置初始化；无需新增 Alembic 迁移）。
- **新增依赖**：无。
