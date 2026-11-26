"""Unit tests for RouterService hard filtering, explicit compliance, and policy groups."""

from collections.abc import Sequence
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import pytest

from maas_gateway.core.errors import ComplianceViolationError, NoAvailableModelError
from maas_gateway.modules.adapters import ChatCompletionRequest
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)
from maas_gateway.modules.router import (
    PolicyGroupConfig,
    RouteIntent,
    RouterService,
    RouteScene,
    RouteSLA,
)


class _StubRegistry:
    def __init__(self, models: Sequence[ModelRecord]) -> None:
        self._models = tuple(models)
        self._by_id = {m.model_id: m for m in models}

    def get_model(self, model_id: str) -> ModelRecord | None:
        return self._by_id.get(model_id)

    def list_models(self) -> tuple[ModelRecord, ...]:
        return self._models


def _make_model(
    model_id: str,
    *,
    compliance: ComplianceLevel = ComplianceLevel.L1_PUBLIC,
    health: HealthStatus = HealthStatus.ACTIVE,
    quality_tier: int = 4,
    baseline_ttft_ms: int = 300,
    context_window: int = 8192,
    streaming: bool = True,
    tool_calling: bool = True,
    json_schema: bool = True,
) -> ModelRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return ModelRecord(
        model_id=model_id,
        provider=ProviderType.VLLM,
        upstream_model=model_id,
        api_base="http://127.0.0.1:8000/v1",
        context_window=context_window,
        max_output_tokens=min(4096, context_window),
        capabilities=ModelCapabilities(
            streaming=streaming,
            tool_calling=tool_calling,
            json_schema=json_schema,
        ),
        quality_tier=quality_tier,
        baseline_ttft_ms=baseline_ttft_ms,
        input_price_per_1m=Decimal("1.0"),
        output_price_per_1m=Decimal("2.0"),
        deployment_region="cn-local",
        deployment_type=(
            DeploymentType.PRIVATE_GPU
            if compliance is ComplianceLevel.L3_CONFIDENTIAL
            else DeploymentType.PUBLIC_API
        ),
        compliance_level=compliance,
        health_status=health,
        created_at=now,
        updated_at=now,
    )


def _auth(
    *,
    allowed_models: list[str] | None = None,
    max_compliance: str = "L3_CONFIDENTIAL",
) -> AuthContext:
    return AuthContext(
        tenant_id="ten_1",
        cost_center_id="cc_1",
        key_id="key_1",
        allowed_models=allowed_models or ["*"],
        max_compliance_level=max_compliance,
    )


def _req(model: str = "auto", **extra: Any) -> ChatCompletionRequest:
    return ChatCompletionRequest.model_validate(
        {
            "model": model,
            "messages": [{"role": "user", "content": "hello"}],
            **extra,
        }
    )


def test_rtr03_compliance_hard_filter_excludes_public_cloud() -> None:
    """RTR-03/04: L3_CONFIDENTIAL filters out L1_PUBLIC cloud model even with higher tier."""
    private_m = _make_model(
        "qwen-14b-private",
        compliance=ComplianceLevel.L3_CONFIDENTIAL,
        quality_tier=4,
    )
    cloud_m = _make_model(
        "cloud-fast-model",
        compliance=ComplianceLevel.L1_PUBLIC,
        quality_tier=5,
        baseline_ttft_ms=100,
    )
    router = RouterService(_StubRegistry([private_m, cloud_m]))  # type: ignore[arg-type]

    decision = router.route(
        _req("auto"),
        _auth(),
        RouteIntent(sla=RouteSLA.LOW_COST, compliance=ComplianceLevel.L3_CONFIDENTIAL),
    )
    assert decision.selected_model.model_id == "qwen-14b-private"
    assert decision.reason.strategy == "auto"
    assert decision.reason.compliance == "L3_CONFIDENTIAL"
    assert decision.reason.filtered_out == {"compliance": 1}
    assert decision.reason.fallback_chain == ["qwen-14b-private"]


def test_rtr03_capability_hard_filter_tools_and_json_schema() -> None:
    """RTR-03: tools and response_format filter out models missing required capabilities."""
    plain = _make_model("plain-model", quality_tier=5, tool_calling=False, json_schema=False)
    capable = _make_model("capable-model", quality_tier=3, tool_calling=True, json_schema=True)
    router = RouterService(_StubRegistry([plain, capable]))  # type: ignore[arg-type]

    d_tools = router.route(
        _req(
            "auto",
            tools=[{"type": "function", "function": {"name": "ping", "parameters": {}}}],
        ),
        _auth(),
    )
    assert d_tools.selected_model.model_id == "capable-model"
    assert d_tools.reason.filtered_out == {"capability": 1}

    d_json = router.route(
        _req("auto", response_format={"type": "json_object"}),
        _auth(),
    )
    assert d_json.selected_model.model_id == "capable-model"
    assert d_json.reason.filtered_out == {"capability": 1}


def test_rtr03_context_window_hard_filter() -> None:
    """RTR-03: estimated_input_tokens exceeding context_window filters out small models."""
    small = _make_model("small-ctx", context_window=1024, quality_tier=5)
    large = _make_model("large-ctx", context_window=32768, quality_tier=4)
    router = RouterService(_StubRegistry([small, large]))  # type: ignore[arg-type]

    decision = router.route(_req("auto"), _auth(), estimated_input_tokens=2048)
    assert decision.selected_model.model_id == "large-ctx"
    assert decision.reason.filtered_out == {"context_window": 1}


def test_rtr03_health_and_permission_hard_filter() -> None:
    """RTR-03: degraded/disabled and unauthorized models are excluded from smart routing."""
    degraded = _make_model("m-degraded", health=HealthStatus.DEGRADED, quality_tier=5)
    disabled = _make_model("m-disabled", health=HealthStatus.DISABLED, quality_tier=5)
    forbidden = _make_model("m-forbidden", health=HealthStatus.ACTIVE, quality_tier=5)
    allowed = _make_model("m-allowed", health=HealthStatus.ACTIVE, quality_tier=3)
    router = RouterService(
        _StubRegistry([degraded, disabled, forbidden, allowed])  # type: ignore[arg-type]
    )

    decision = router.route(
        _req("auto"),
        _auth(allowed_models=["m-allowed", "m-degraded", "m-disabled"]),
    )
    assert decision.selected_model.model_id == "m-allowed"
    assert decision.reason.filtered_out == {"health": 2, "permission": 1}


def test_rtr03_no_available_model_raises_503() -> None:
    """RTR-03: empty candidate set after hard filtering raises 503 no_available_model."""
    cloud = _make_model("cloud-model", compliance=ComplianceLevel.L1_PUBLIC)
    router = RouterService(_StubRegistry([cloud]))  # type: ignore[arg-type]

    with pytest.raises(NoAvailableModelError) as exc_info:
        router.route(
            _req("auto"),
            _auth(),
            RouteIntent(compliance=ComplianceLevel.L3_CONFIDENTIAL),
        )
    assert exc_info.value.http_status == 503
    assert exc_info.value.code == "no_available_model"


def test_rtr01_explicit_mode_compliance_violation_raises_403() -> None:
    """RTR-01: explicit model with lower compliance than X-Maas-Compliance raises 403."""
    cloud = _make_model("cloud-model", compliance=ComplianceLevel.L1_PUBLIC)
    router = RouterService(_StubRegistry([cloud]))  # type: ignore[arg-type]

    with pytest.raises(ComplianceViolationError) as exc_info:
        router.route(
            _req("cloud-model"),
            _auth(),
            RouteIntent(compliance=ComplianceLevel.L3_CONFIDENTIAL),
        )
    assert exc_info.value.http_status == 403
    assert exc_info.value.code == "compliance_violation"


def test_rtr01_policy_group_routing() -> None:
    """RTR-01: named virtual policy group applies default scene and compliance floor."""
    private_m = _make_model("qwen-coder-private", compliance=ComplianceLevel.L3_CONFIDENTIAL)
    cloud_m = _make_model("cloud-chat", compliance=ComplianceLevel.L1_PUBLIC, quality_tier=5)
    router = RouterService(
        _StubRegistry([private_m, cloud_m]),  # type: ignore[arg-type]
        policy_groups={
            "coding": PolicyGroupConfig(
                scene=RouteScene.CODING,
                compliance=ComplianceLevel.L3_CONFIDENTIAL,
            )
        },
    )

    decision = router.route(_req("coding"), _auth())
    assert decision.selected_model.model_id == "qwen-coder-private"
    assert decision.effective_scene == "coding"
    assert decision.reason.strategy == "policy:coding"
    assert decision.reason.compliance == "L3_CONFIDENTIAL"
