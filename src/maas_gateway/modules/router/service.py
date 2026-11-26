"""Model Router service for explicit and compliance-aware smart routing (RTR-01~04)."""

from collections.abc import Mapping
from typing import Any

from maas_gateway.core.errors import (
    ComplianceViolationError,
    ModelNotAllowedError,
    ModelNotFoundError,
    ModelUnavailableError,
    NoAvailableModelError,
)
from maas_gateway.modules.adapters import ChatCompletionRequest
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.modules.registry import (
    ComplianceLevel,
    HealthStatus,
    ModelRecord,
    RegistryService,
)
from maas_gateway.modules.router.filters import COMPLIANCE_RANK, filter_candidates
from maas_gateway.modules.router.latency import LatencyTracker
from maas_gateway.modules.router.schemas import (
    PolicyGroupConfig,
    RouteDecision,
    RouteIntent,
    RouteReason,
)
from maas_gateway.modules.router.scorer import (
    CandidateScorer,
    RoutingPolicyConfig,
    WeightedCandidateScorer,
)

AUTO_MODEL_NAME = "auto"


def _max_compliance(a: ComplianceLevel, b: ComplianceLevel | None) -> ComplianceLevel:
    if b is None:
        return a
    return a if COMPLIANCE_RANK[a] >= COMPLIANCE_RANK[b] else b


class RouterService:
    """Public entrypoint for Model Router decisions over the in-memory registry snapshot."""

    def __init__(
        self,
        registry: RegistryService,
        *,
        policy_groups: Mapping[str, PolicyGroupConfig | dict[str, Any]] | None = None,
        scorer: CandidateScorer | None = None,
        latency_tracker: LatencyTracker | None = None,
        explicit_fallback_enabled: bool = False,
    ) -> None:
        self._registry = registry
        self._explicit_fallback_enabled = explicit_fallback_enabled
        self._latency_tracker = latency_tracker or LatencyTracker()
        self._weighted_scorer: WeightedCandidateScorer | None = (
            None
            if scorer is not None
            else WeightedCandidateScorer(latency_tracker=self._latency_tracker)
        )
        self._scorer: CandidateScorer = (
            scorer if scorer is not None else self._weighted_scorer  # type: ignore[assignment]
        )
        self._policy_groups: dict[str, PolicyGroupConfig] = {}
        if policy_groups:
            for name, raw in policy_groups.items():
                self._policy_groups[name] = (
                    raw
                    if isinstance(raw, PolicyGroupConfig)
                    else PolicyGroupConfig.model_validate(raw)
                )

    def record_ttft(self, model_id: str, ttft_ms: float) -> float:
        """Feed back observed TTFT (ms) into the in-memory EWMA latency tracker."""
        return self._latency_tracker.record(model_id, ttft_ms)

    def get_routing_policy(self) -> RoutingPolicyConfig:
        """Return the active SLA weights and virtual policy group configuration."""
        sla_weights = (
            self._weighted_scorer.get_sla_weights()
            if self._weighted_scorer is not None
            else RoutingPolicyConfig().sla_weights
        )
        return RoutingPolicyConfig(
            sla_weights=sla_weights,
            policy_groups=dict(self._policy_groups),
        )

    def update_routing_policy(self, policy: RoutingPolicyConfig) -> RoutingPolicyConfig:
        """Hot-reload SLA weights and virtual policy groups in memory."""
        if self._weighted_scorer is not None:
            self._weighted_scorer.update_sla_weights(policy.sla_weights)
        self._policy_groups = dict(policy.policy_groups)
        return self.get_routing_policy()

    def _route_explicit(
        self,
        request: ChatCompletionRequest,
        auth: AuthContext,
        intent: RouteIntent,
        *,
        estimated_input_tokens: int = 0,
    ) -> RouteDecision:
        model = self._registry.get_model(request.model)
        if model is None:
            raise ModelNotFoundError(f"Model '{request.model}' not found")

        if "*" not in auth.allowed_models and model.model_id not in auth.allowed_models:
            raise ModelNotAllowedError(f"Model '{model.model_id}' is not allowed for this API key")

        if model.health_status is HealthStatus.DISABLED:
            raise ModelUnavailableError(f"Model '{model.model_id}' is currently unavailable")

        if COMPLIANCE_RANK[model.compliance_level] < COMPLIANCE_RANK[intent.compliance]:
            raise ComplianceViolationError(
                f"Model '{model.model_id}' ({model.compliance_level.value}) does not satisfy "
                f"required compliance level '{intent.compliance.value}'"
            )

        candidates: list[ModelRecord] = [model]
        if self._explicit_fallback_enabled:
            required_floor = _max_compliance(intent.compliance, model.compliance_level)
            backups = filter_candidates(
                [m for m in self._registry.list_models() if m.model_id != model.model_id],
                request=request,
                auth=auth,
                required_compliance=required_floor,
                estimated_input_tokens=estimated_input_tokens,
            ).candidates
            if backups:
                candidates.extend(self._scorer.rank(backups, intent=intent))

        reason = RouteReason(
            strategy="explicit",
            selected=model.model_id,
            compliance=intent.compliance.value,
            scene=intent.scene.value if intent.scene is not None else None,
            sla=intent.sla.value if intent.sla is not None else None,
            candidates=len(candidates),
            fallback_chain=[m.model_id for m in candidates],
        )
        return RouteDecision(
            selected_model=model,
            candidates=tuple(candidates),
            reason=reason,
            effective_scene=intent.scene.value if intent.scene is not None else None,
            effective_sla=intent.sla,
            effective_compliance=intent.compliance,
        )

    def _route_smart(
        self,
        request: ChatCompletionRequest,
        auth: AuthContext,
        intent: RouteIntent,
        *,
        estimated_input_tokens: int,
        policy_group: PolicyGroupConfig | None,
    ) -> RouteDecision:
        effective_scene = intent.scene or (policy_group.scene if policy_group else None)
        effective_sla = intent.sla or (policy_group.sla if policy_group else None)
        effective_compliance = _max_compliance(
            intent.compliance,
            policy_group.compliance if policy_group else None,
        )
        effective_intent = RouteIntent(
            scene=effective_scene,
            sla=effective_sla,
            compliance=effective_compliance,
        )

        filter_result = filter_candidates(
            self._registry.list_models(),
            request=request,
            auth=auth,
            required_compliance=effective_compliance,
            estimated_input_tokens=estimated_input_tokens,
            policy_allowed_models=policy_group.allowed_models if policy_group else None,
        )
        if not filter_result.candidates:
            raise NoAvailableModelError(
                "No available model satisfies routing constraints "
                f"(compliance={effective_compliance.value})"
            )

        selected_score: float | None = None
        if isinstance(self._scorer, WeightedCandidateScorer):
            scored = self._scorer.rank_with_scores(
                filter_result.candidates,
                intent=effective_intent,
            )
            ranked: list[ModelRecord] = [item.model for item in scored]
            selected_score = scored[0].score
        else:
            ranked = self._scorer.rank(
                filter_result.candidates,
                intent=effective_intent,
            )
        selected = ranked[0]
        strategy = AUTO_MODEL_NAME if policy_group is None else f"policy:{request.model}"
        reason = RouteReason(
            strategy=strategy,
            selected=selected.model_id,
            compliance=effective_compliance.value,
            scene=effective_scene.value if effective_scene is not None else None,
            sla=effective_sla.value if effective_sla is not None else None,
            candidates=len(ranked),
            filtered_out=filter_result.filtered_out,
            fallback_chain=[m.model_id for m in ranked],
            score=selected_score,
        )
        return RouteDecision(
            selected_model=selected,
            candidates=tuple(ranked),
            reason=reason,
            effective_scene=effective_scene.value if effective_scene is not None else None,
            effective_sla=effective_sla,
            effective_compliance=effective_compliance,
        )

    def route(
        self,
        request: ChatCompletionRequest,
        auth: AuthContext,
        intent: RouteIntent | None = None,
        *,
        estimated_input_tokens: int = 0,
    ) -> RouteDecision:
        """Select a target model (explicit or smart auto/policy-group) with route reason."""
        req_intent = intent or RouteIntent()
        if request.model == AUTO_MODEL_NAME:
            return self._route_smart(
                request,
                auth,
                req_intent,
                estimated_input_tokens=estimated_input_tokens,
                policy_group=None,
            )
        policy_group = self._policy_groups.get(request.model)
        if policy_group is not None:
            return self._route_smart(
                request,
                auth,
                req_intent,
                estimated_input_tokens=estimated_input_tokens,
                policy_group=policy_group,
            )
        return self._route_explicit(
            request,
            auth,
            req_intent,
            estimated_input_tokens=estimated_input_tokens,
        )
