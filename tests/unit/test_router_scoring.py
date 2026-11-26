"""Unit tests for LatencyTracker and WeightedCandidateScorer (RTR-03)."""

from datetime import datetime, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)
from maas_gateway.modules.router import (
    LatencyTracker,
    RouteIntent,
    RouteScene,
    RouteSLA,
    SLAWeights,
    WeightedCandidateScorer,
)


def _model(
    model_id: str,
    *,
    input_price: str = "1.0",
    output_price: str = "2.0",
    baseline_ttft_ms: int = 300,
    quality_tier: int = 4,
    reasoning: bool = False,
) -> ModelRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return ModelRecord(
        model_id=model_id,
        provider=ProviderType.VLLM,
        upstream_model=model_id,
        api_base="http://127.0.0.1:8000/v1",
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(
            streaming=True,
            tool_calling=True,
            json_schema=True,
            reasoning=reasoning,
        ),
        quality_tier=quality_tier,
        baseline_ttft_ms=baseline_ttft_ms,
        input_price_per_1m=Decimal(input_price),
        output_price_per_1m=Decimal(output_price),
        deployment_region="cn-local",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
        health_status=HealthStatus.ACTIVE,
        created_at=now,
        updated_at=now,
    )


def test_rtr03_low_cost_sla_prefers_cheaper_model() -> None:
    """RTR-03: low_cost SLA weights favor cheaper unit price over higher quality_tier."""
    cheap = _model("cheap-model", input_price="0.5", output_price="1.0", quality_tier=3)
    expensive = _model("expensive-model", input_price="20.0", output_price="60.0", quality_tier=5)
    scorer = WeightedCandidateScorer()

    ranked = scorer.rank_with_scores([expensive, cheap], intent=RouteIntent(sla=RouteSLA.LOW_COST))
    assert ranked[0].model.model_id == "cheap-model"
    assert ranked[0].score > ranked[1].score


def test_rtr03_high_quality_sla_prefers_higher_tier() -> None:
    """RTR-03: high_quality SLA weights favor flagship quality_tier and coding reasoning bonus."""
    cheap = _model("cheap-model", input_price="0.5", output_price="1.0", quality_tier=3)
    flagship = _model(
        "flagship-model",
        input_price="20.0",
        output_price="60.0",
        quality_tier=5,
        reasoning=True,
    )
    scorer = WeightedCandidateScorer()

    ranked = scorer.rank_with_scores(
        [cheap, flagship],
        intent=RouteIntent(sla=RouteSLA.HIGH_QUALITY, scene=RouteScene.CODING),
    )
    assert ranked[0].model.model_id == "flagship-model"


def test_rtr03_low_latency_sla_uses_live_ttft_over_baseline() -> None:
    """RTR-03: degraded live EWMA TTFT causes low_latency SLA to demote model-a below model-b."""
    tracker = LatencyTracker(alpha=0.5)
    tracker.record("model-a", 3000.0)
    tracker.record("model-b", 350.0)

    model_a = _model("model-a", baseline_ttft_ms=200, quality_tier=4)
    model_b = _model("model-b", baseline_ttft_ms=400, quality_tier=4)
    scorer = WeightedCandidateScorer(latency_tracker=tracker)

    ranked = scorer.rank_with_scores(
        [model_a, model_b],
        intent=RouteIntent(sla=RouteSLA.LOW_LATENCY),
    )
    assert ranked[0].model.model_id == "model-b"


def test_rtr03_tie_break_is_deterministic() -> None:
    """RTR-03: identical candidates break ties deterministically by model_id ASC."""
    m_z = _model("model-z")
    m_a = _model("model-a")
    scorer = WeightedCandidateScorer()

    ranked = scorer.rank([m_z, m_a], intent=RouteIntent(sla=RouteSLA.BALANCED))
    assert [m.model_id for m in ranked] == ["model-a", "model-z"]

    with pytest.raises(ValidationError):
        SLAWeights(cost=0.0, latency=0.0, quality=0.0)
    with pytest.raises(ValidationError):
        SLAWeights(cost=-0.1, latency=0.5, quality=0.5)
