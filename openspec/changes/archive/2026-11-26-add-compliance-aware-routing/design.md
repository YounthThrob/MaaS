# Design: add-compliance-aware-routing

## Context

本设计实现路线图 **2.1 `add-compliance-aware-routing`**（动机与范围见 [proposal.md](./proposal.md)，外部行为契约见 [specs/model-router/spec.md](./specs/model-router/spec.md)）。

前置依赖均已在 Phase 1 落地：
- `RegistryService`（`modules/registry/service.py`）维护进程内只读快照 `get_model()` / `list_models()`，热路径零 DB IO。
- `AuthContext`（`modules/gateway/schemas.py`）携带 `allowed_models` 与 `max_compliance_level`。
- `ChatPipeline`（`pipeline/chat.py`）编排非流式与 SSE 流式请求。

## Goals / Non-Goals

**Goals:**
- 建立独立的 `maas_gateway.modules.router` 模块，严格遵守 `api → pipeline → modules/router/service → modules/registry/service → core` 分层约束（不跨模块访问 `registry.repository` 或 ORM）。
- 实现显式模式与智能策略模式（`auto` 及配置的虚拟策略组）统一路由决策，覆盖五维硬过滤（健康、权限、合规、能力、上下文窗口）。
- 通过 `CandidateScorer(Protocol)` 为 `2.2 add-sla-weighted-scoring` 预留清晰扩展点，通过 `RouteDecision.candidates`（有序候选链）为 `2.3 add-upstream-fallback` 预留清晰输入。
- 保证 100% 向后兼容 Phase 1 既有 295 个自动化测试。

**Non-Goals:**
- 本 Change 不实现成本/延迟/质量加权公式（留给 `2.2`）。
- 本 Change 不实现上游失败后的自动 Fallback 重试循环（留给 `2.3`）。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `src/maas_gateway/core/config.py` & `.env.example` | 新增 `router_policy_groups: dict[str, dict[str, Any]] = Field(default_factory=dict)`（环境变量 `MAAS_ROUTER_POLICY_GROUPS`，可选声明虚拟策略组的默认 `scene`/`sla`/`compliance`/`allowed_models`）。 |
| `src/maas_gateway/core/errors.py` | 新增 `InvalidRouteHeaderError(InvalidRequestError)`（400，`invalid_route_header`）、`ComplianceViolationError(PermissionDeniedError)`（403，`compliance_violation`）、`NoAvailableModelError(ModelUnavailableError)`（503，`no_available_model`）。 |
| `src/maas_gateway/modules/router/schemas.py` | 定义 `RouteScene`、`RouteSLA`、`RouteIntent`、`PolicyGroupConfig`、`RouteReason`、`RouteDecision` 与 `parse_route_intent(scene, sla, compliance)` 校验函数。 |
| `src/maas_gateway/modules/router/filters.py` | 纯内存五维硬过滤引擎 `filter_candidates(...) -> FilterResult(candidates, filtered_out)`。 |
| `src/maas_gateway/modules/router/scorer.py` | 定义 `CandidateScorer(Protocol)` 与默认基线实现 `DefaultCandidateScorer`（`quality_tier DESC, baseline_ttft_ms ASC, model_id ASC`）。 |
| `src/maas_gateway/modules/router/service.py` | `RouterService` 对外唯一入口：`route(request, auth, intent, *, estimated_input_tokens) -> RouteDecision`。 |
| `src/maas_gateway/modules/router/__init__.py` | 导出 `RouterService`、`RouteIntent`、`RouteDecision`、`RouteReason`、`RouteScene`、`RouteSLA`、`CandidateScorer`、`PolicyGroupConfig`、`parse_route_intent`。 |
| `src/maas_gateway/pipeline/chat.py` | 注入 `RouterService`（可选默认构造以兼容既有单测），在 `complete()` / `stream_complete()` 中委托 `RouterService.route()` 选型并输出 `X-Maas-Route-Reason`。 |
| `src/maas_gateway/api/v1/chat.py` | 读取 `X-Maas-Scene`、`X-Maas-SLA`、`X-Maas-Compliance` 经 `parse_route_intent()` 校验后传入 `ChatPipeline`。 |
| `src/maas_gateway/main.py` | 在 `lifespan` 中实例化 `RouterService(registry_service, policy_groups=...)` 并注入 `ChatPipeline` 与 `app.state.router_service`。 |

## Decisions

### 决策 1：合规等级双边边界语义
- **数据合规下限（`X-Maas-Compliance`）**：声明本次请求数据的敏感等级，默认 `L1_PUBLIC`。要求选中模型满足 `rank(model.compliance_level) >= rank(required_compliance)`，确保机密数据不流向低合规模型。
- **租户 Key 合规上限（`auth.max_compliance_level`）**：保持 `1.5` 既有语义，要求 `rank(model.compliance_level) <= rank(auth.max_compliance_level)`。
- **显式模式校验**：当客户端显式指定 `model_id` 时，若 `rank(model.compliance_level) < rank(required_compliance)`，返回 HTTP `403 compliance_violation`；若未传 `X-Maas-Compliance`（默认 `L1_PUBLIC`），所有合法模型均满足 `>= L1_PUBLIC`，完全兼容 Phase 1 既有行为。

### 决策 2：显式模式与策略模式的路由判定规则
- 当 `request.model == "auto"` 或 `request.model in self._policy_groups` 时，进入**智能策略模式**。
- 其余情况进入**显式指定模式**：按 `registry.get_model(request.model)` 查找，依次校验存在性（404 `model_not_found`）、授权（403 `model_not_allowed`）、健康（`disabled` → 503 `model_unavailable`）、合规（`model.compliance_level < required_compliance` → 403 `compliance_violation`）。

### 决策 3：硬过滤统计与 `X-Maas-Route-Reason` 结构
- `RouteReason` 序列化为紧凑 JSON（`separators=(",", ":")`），包含字段：
  - `strategy`：`explicit` | `auto` | `policy:<name>`
  - `selected`：选中 `model_id`
  - `compliance`：生效的合规要求（如 `"L3_CONFIDENTIAL"`）
  - `scene` / `sla`：若提供则包含
  - `candidates`：通过硬过滤的候选数量
  - `filtered_out`：按维度统计被过滤模型数（如 `{"compliance": 1, "health": 1}`，仅含非零项）
  - `fallback_chain`：按优先级排序的候选 `model_id` 列表
- 显式模式下保留 `{"strategy":"explicit","selected":"<id>",...}`，100% 兼容 Phase 1 既有断言。

## Hot-Path Performance Impact

- 全程在进程内存中遍历 `RegistryService.list_models()` 只读元组（典型规模数个至数十个模型），无任何 DB/网络 IO，预计 P99 < 0.2 ms。
