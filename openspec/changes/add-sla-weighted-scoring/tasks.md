# Tasks

## 1. 实时 TTFT 追踪器与多维加权打分器

- [ ] 1.1 新建 `src/maas_gateway/modules/router/latency.py`，实现进程内 EWMA `LatencyTracker`（`record(model_id, ttft_ms)`、`get_ttft(model_id)`）。
- [ ] 1.2 扩展 `src/maas_gateway/modules/router/scorer.py`，实现 `SLAWeights`、`RoutingPolicyConfig` 与 `WeightedCandidateScorer`（支持 `low_cost`、`low_latency`、`high_quality`、`balanced` 权重与场景偏好加权），将 `score` 填入 `RouteReason`。
- [ ] 1.3 编写单元测试 `tests/unit/test_router_scoring.py`，覆盖 `test_rtr03_low_cost_sla_prefers_cheaper_model`、`test_rtr03_high_quality_sla_prefers_higher_tier`、`test_rtr03_low_latency_sla_uses_live_ttft_over_baseline` 与 `test_rtr03_tie_break_is_deterministic`。

## 2. RouterService 集成、Pipeline TTFT 反馈与控制面路由策略 API

- [ ] 2.1 在 `RouterService` 中集成 `WeightedCandidateScorer` 与 `LatencyTracker`，新增 `record_ttft()`、`get_routing_policy()`、`update_routing_policy()`；在 `ChatPipeline` 中向 `RouterService` 上报实际 TTFT。
- [ ] 2.2 新建 `src/maas_gateway/api/admin/policies.py` 实现 `GET/PUT /admin/v1/policies/routing` 并注册至 `admin_router`（受 `require_admin` 保护）。
- [ ] 2.3 编写集成测试 `tests/integration/test_router_scoring_api.py`，覆盖 `test_rtr03_api_sla_routing_selection_200`、`test_rtr03_api_live_ttft_updates_low_latency_routing`、`test_rtr03_admin_routing_policy_get_put_200` 与 `test_rtr03_admin_routing_policy_invalid_weights_400`。

## 3. 全量质量门禁

- [ ] 3.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过。
