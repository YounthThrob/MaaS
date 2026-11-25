"""Unit tests for RegistryService.list_accessible_models visibility filtering (GW-03, REG S1)."""

from decimal import Decimal
from typing import Any

from maas_gateway.core.clock import SystemClock
from maas_gateway.modules.registry.schemas import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)
from maas_gateway.modules.registry.service import RegistryService


def _model(
    model_id: str,
    *,
    compliance: ComplianceLevel = ComplianceLevel.L1_PUBLIC,
    deployment: DeploymentType = DeploymentType.PUBLIC_API,
    health: HealthStatus = HealthStatus.ACTIVE,
) -> ModelRecord:
    return ModelRecord(
        model_id=model_id,
        provider=ProviderType.VLLM
        if deployment is DeploymentType.PRIVATE_GPU
        else ProviderType.OPENAI,
        upstream_model=model_id,
        api_base="http://127.0.0.1:8000/v1",
        context_window=8192,
        max_output_tokens=2048,
        capabilities=ModelCapabilities(),
        quality_tier=4,
        baseline_ttft_ms=300,
        input_price_per_1m=Decimal("0"),
        output_price_per_1m=Decimal("0"),
        deployment_region="cn-local",
        deployment_type=deployment,
        compliance_level=compliance,
        health_status=health,
    )


def _service_with_models(models: list[ModelRecord]) -> RegistryService:
    dummy_sf: Any = None  # Any: unit test only exercises in-memory snapshot
    svc = RegistryService(dummy_sf, SystemClock())
    svc._replace_snapshot(models)
    return svc


def test_gw03_reg_s1_list_models_excludes_unauthorized_disabled_and_degraded() -> None:
    """GW-03/REG S1: Exclude unauthorized, disabled, and degraded models."""
    svc = _service_with_models(
        [
            _model(
                "qwen-14b-private",
                compliance=ComplianceLevel.L3_CONFIDENTIAL,
                deployment=DeploymentType.PRIVATE_GPU,
                health=HealthStatus.ACTIVE,
            ),
            _model("deepseek-r1", health=HealthStatus.ACTIVE),
            _model("legacy-model", health=HealthStatus.DISABLED),
            _model("down-model", health=HealthStatus.DEGRADED),
        ]
    )
    visible = svc.list_accessible_models(
        allowed_models=["qwen-14b-private", "legacy-model", "down-model"],
        max_compliance_level="L3_CONFIDENTIAL",
    )
    assert [m.model_id for m in visible] == ["qwen-14b-private"]


def test_gw03_list_models_wildcard_and_max_compliance_level_filtering() -> None:
    """GW-03: Wildcard '*' combined with max_compliance_level filters higher-tier models."""
    svc = _service_with_models(
        [
            _model("public-fast", compliance=ComplianceLevel.L1_PUBLIC),
            _model("internal-chat", compliance=ComplianceLevel.L2_INTERNAL),
            _model(
                "qwen-14b-private",
                compliance=ComplianceLevel.L3_CONFIDENTIAL,
                deployment=DeploymentType.PRIVATE_GPU,
            ),
        ]
    )
    visible = svc.list_accessible_models(
        allowed_models=["*"],
        max_compliance_level="L2_INTERNAL",
    )
    assert [m.model_id for m in visible] == ["internal-chat", "public-fast"]


def test_reg_s1_list_models_returns_empty_list_when_none_accessible() -> None:
    """REG S1: Return empty list when allowed_models is empty or no model is active."""
    svc = _service_with_models(
        [
            _model("disabled-only", health=HealthStatus.DISABLED),
            _model("degraded-only", health=HealthStatus.DEGRADED),
        ]
    )
    assert svc.list_accessible_models([], "L3_CONFIDENTIAL") == []
    assert svc.list_accessible_models(["*"], "L3_CONFIDENTIAL") == []
