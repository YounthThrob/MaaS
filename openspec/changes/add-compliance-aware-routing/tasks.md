# Tasks

## 1. 配置、错误类型与 Router 契约模型

- [ ] 1.1 在 `src/maas_gateway/core/config.py` 新增 `router_policy_groups: dict[str, dict[str, Any]] = Field(default_factory=dict)`（`MAAS_ROUTER_POLICY_GROUPS`），同步更新 `.env.example`；在 `src/maas_gateway/core/errors.py` 新增 `InvalidRouteHeaderError`（400，`invalid_route_header`）、`ComplianceViolationError`（403，`compliance_violation`）与 `NoAvailableModelError`（503，`no_available_model`）。验证：`uv run mypy src` 零错误。
- [ ] 1.2 新建 `src/maas_gateway/modules/router/schemas.py`，定义 `RouteScene`、`RouteSLA`、`RouteIntent`、`PolicyGroupConfig`、`RouteReason`、`RouteDecision` 及 `parse_route_intent()`（解析并校验 `X-Maas-Scene`、`X-Maas-SLA`、`X-Maas-Compliance`）。验证：单元测试覆盖合法解析与非法值抛出 `InvalidRouteHeaderError`。
- [ ] 1.3 编写单元测试 `tests/unit/test_router_schemas.py`，覆盖 `test_rtr02_valid_route_headers_parsed` 与 `test_rtr02_invalid_route_headers_raise_400`。

## 2. 五维硬过滤、基线排序器与 RouterService

- [ ] 2.1 新建 `src/maas_gateway/modules/router/filters.py`，实现纯内存五维硬过滤（健康 `active`、Key 权限、合规等级双边校验、能力矩阵 `streaming`/`tool_calling`/`json_schema`、上下文窗口 `context_window >= estimated_input_tokens`）及分维度过滤统计 `filtered_out`。
- [ ] 2.2 新建 `src/maas_gateway/modules/router/scorer.py`（定义可插拔 `CandidateScorer` 协议与 `DefaultCandidateScorer` 基线排序）与 `src/maas_gateway/modules/router/service.py`（实现 `RouterService.route()` 支持显式模式、`auto` 模式及虚拟策略组模式，并生成结构化 `RouteReason`）；导出至 `src/maas_gateway/modules/router/__init__.py`。
- [ ] 2.3 编写单元测试 `tests/unit/test_router_service.py`，覆盖 `test_rtr03_compliance_hard_filter_excludes_public_cloud`、`test_rtr03_capability_hard_filter_tools_and_json_schema`、`test_rtr03_context_window_hard_filter`、`test_rtr03_health_and_permission_hard_filter`、`test_rtr03_no_available_model_raises_503`、`test_rtr01_explicit_mode_compliance_violation_raises_403` 与 `test_rtr01_policy_group_routing`。

## 3. Pipeline、Data-Plane API 与 Lifespan 装配

- [ ] 3.1 扩展 `src/maas_gateway/pipeline/chat.py` 注入 `RouterService`（可选默认构造保持向后兼容），在 `complete()` 与 `stream_complete()` 中委托 `RouterService.route()` 完成选型与 `X-Maas-Route-Reason` 生成。
- [ ] 3.2 扩展 `src/maas_gateway/api/v1/chat.py` 解析 `X-Maas-Scene`、`X-Maas-SLA`、`X-Maas-Compliance` 并透传 `RouteIntent` 至 `ChatPipeline`；更新 `src/maas_gateway/main.py` 在 `lifespan` 中装配 `RouterService` 并挂载 `app.state.router_service`。

## 4. 端到端集成测试与全量质量门禁

- [ ] 4.1 编写集成测试 `tests/integration/test_compliance_routing_api.py`（临时 SQLite + `respx` mock 上游），覆盖 `test_rtr02_api_invalid_route_header_400`、`test_rtr01_api_explicit_compliance_violation_403`、`test_rtr03_api_auto_compliance_routes_to_private_gpu_200`、`test_rtr03_api_auto_capability_and_context_filter_200`、`test_rtr03_api_auto_no_available_model_503`、`test_rtr01_api_policy_group_routing_200` 与 `test_rtr04_api_streaming_auto_route_reason_header_200`。
- [ ] 4.2 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过，确认全部测试与覆盖率满足 `AGENTS.md` §6 要求。
