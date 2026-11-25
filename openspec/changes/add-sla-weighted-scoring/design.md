# Design: add-sla-weighted-scoring

## Context

本设计实现路线图 **2.2 `add-sla-weighted-scoring`**（依赖 `2.1 add-compliance-aware-routing`）。

## Goals / Non-Goals

- **Goals**: 以纯内存 O(N) 计算完成多维加权打分（< 0.2 ms），支持四类 SLA 预设权重与场景加权，结合实时 TTFT 反馈动态修正延迟分，并提供 `/admin/v1/policies/routing` 热更新接口。
- **Non-Goals**: 不在打分路径中访问数据库；不引入外部 ML 模型推理。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `src/maas_gateway/modules/router/latency.py` | `LatencyTracker`：按 `model_id` 维护进程内 EWMA 实际 TTFT（默认 `alpha=0.3`），无样本时返回 `model.baseline_ttft_ms`。 |
| `src/maas_gateway/modules/router/scorer.py` | 新增 `SLAWeights`、`RoutingPolicyConfig` 与 `WeightedCandidateScorer`（实现 `CandidateScorer` 协议），计算归一化 `cost_score` / `latency_score` / `quality_score` 并返回 `(model, score)` 有序列表。 |
| `src/maas_gateway/modules/router/service.py` | 集成 `WeightedCandidateScorer` 与 `LatencyTracker`，提供 `record_ttft(model_id, ttft_ms)`、`get_routing_policy()`、`update_routing_policy()`，并将 `score` 填入 `RouteReason`。 |
| `src/maas_gateway/api/admin/policies.py` | 新增 `GET /admin/v1/policies/routing` 与 `PUT /admin/v1/policies/routing`（挂入 `admin_router` 并受 `require_admin` 保护）。 |
| `src/maas_gateway/pipeline/chat.py` | 请求拿到首 Token / 完整响应后调用 `router.record_ttft(model_id, ttft_ms)` 反馈真实延迟。 |

## Decisions

### 决策 1：三维度归一化与默认 SLA 权重
- **成本分 `cost_score`**：以综合单价 `unit_cost = input_price_per_1m + output_price_per_1m`（`Decimal` 转浮点归一化仅用于排序，严禁用于计费）按候选集合 min-max 反向归一化（越便宜越接近 `1.0`；仅 1 个候选或单价全相等时为 `1.0`）。
- **延迟分 `latency_score`**：取 `effective_ttft = latency_tracker.get_ttft(model_id) or model.baseline_ttft_ms`，按候选集合 min-max 反向归一化（越快越接近 `1.0`）。
- **质量分 `quality_score`**：`model.quality_tier / 5.0`（范围 `[0.2, 1.0]`），并叠加可选场景偏好加分（如 `coding` 场景下具备 `reasoning=True` 或高 `quality_tier` 的模型获得微调权重，上限截断至 `1.0`）。
- **默认 SLA 权重 `(cost, latency, quality)`**：
  - `low_cost`: `(0.65, 0.20, 0.15)`
  - `low_latency`: `(0.15, 0.70, 0.15)`
  - `high_quality`: `(0.10, 0.15, 0.75)`
  - `balanced`（默认）: `(0.30, 0.35, 0.35)`
- 同分按 `model_id ASC` 确定性打破平局。
