"""Five-dimension in-memory hard filtering for smart routing (RTR-03)."""

from collections.abc import Sequence
from dataclasses import dataclass

from maas_gateway.modules.adapters import (
    ChatCompletionRequest,
    JsonObjectResponseFormat,
    JsonSchemaResponseFormat,
)
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.modules.registry import ComplianceLevel, HealthStatus, ModelRecord

COMPLIANCE_RANK: dict[ComplianceLevel, int] = {
    ComplianceLevel.L1_PUBLIC: 1,
    ComplianceLevel.L2_INTERNAL: 2,
    ComplianceLevel.L3_CONFIDENTIAL: 3,
}


@dataclass(frozen=True)
class FilterResult:
    """Hard-filtered candidate list paired with per-dimension rejection counts."""

    candidates: list[ModelRecord]
    filtered_out: dict[str, int]


def _requires_json_schema(request: ChatCompletionRequest) -> bool:
    return isinstance(
        request.response_format,
        (JsonObjectResponseFormat, JsonSchemaResponseFormat),
    )


def _matches_capabilities(model: ModelRecord, request: ChatCompletionRequest) -> bool:
    caps = model.capabilities
    if request.stream and not caps.streaming:
        return False
    if request.tools and not caps.tool_calling:
        return False
    return not (_requires_json_schema(request) and not caps.json_schema)


def filter_candidates(
    models: Sequence[ModelRecord],
    *,
    request: ChatCompletionRequest,
    auth: AuthContext,
    required_compliance: ComplianceLevel,
    estimated_input_tokens: int = 0,
    policy_allowed_models: Sequence[str] | None = None,
) -> FilterResult:
    """Filter models by policy group, health, permission, compliance, capability, and context."""
    allow_all = "*" in auth.allowed_models
    allowed_set = set(auth.allowed_models)
    policy_set = set(policy_allowed_models) if policy_allowed_models is not None else None

    min_rank = COMPLIANCE_RANK[required_compliance]
    max_rank = COMPLIANCE_RANK[ComplianceLevel(auth.max_compliance_level)]

    candidates: list[ModelRecord] = []
    filtered_out: dict[str, int] = {}

    def _reject(reason: str) -> None:
        filtered_out[reason] = filtered_out.get(reason, 0) + 1

    for model in models:
        if policy_set is not None and model.model_id not in policy_set:
            _reject("policy_group")
            continue
        if model.health_status is not HealthStatus.ACTIVE:
            _reject("health")
            continue
        if not allow_all and model.model_id not in allowed_set:
            _reject("permission")
            continue
        model_rank = COMPLIANCE_RANK[model.compliance_level]
        if model_rank < min_rank or model_rank > max_rank:
            _reject("compliance")
            continue
        if not _matches_capabilities(model, request):
            _reject("capability")
            continue
        if estimated_input_tokens > 0 and model.context_window < estimated_input_tokens:
            _reject("context_window")
            continue
        candidates.append(model)

    return FilterResult(candidates=candidates, filtered_out=filtered_out)
