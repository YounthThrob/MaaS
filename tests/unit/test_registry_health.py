"""Unit tests for HttpUpstreamProber and ModelHealthTracker state machine (REG-05)."""

from datetime import datetime, timezone

import httpx
import pytest
import respx

from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    HttpUpstreamProber,
    ModelCapabilities,
    ModelHealthTracker,
    ModelRecord,
    ProviderType,
)


def _make_model(
    *,
    model_id: str = "qwen-14b-private",
    api_base: str = "http://127.0.0.1:8000/v1",
    api_key_ref: str | None = None,
    health_status: HealthStatus = HealthStatus.ACTIVE,
) -> ModelRecord:
    now = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return ModelRecord(
        model_id=model_id,
        provider=ProviderType.VLLM,
        upstream_model="Qwen2.5-14B-Instruct-AWQ",
        api_base=api_base,
        api_key_ref=api_key_ref,
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(streaming=True, tool_calling=True, json_schema=True),
        quality_tier=4,
        baseline_ttft_ms=300,
        deployment_region="cn-local",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
        health_status=health_status,
        created_at=now,
        updated_at=now,
    )


async def test_reg05_healthy_upstream_keeps_active() -> None:
    """REG-05: 200 OK on /models reports healthy and keeps tracker in ACTIVE."""
    model = _make_model()
    tracker = ModelHealthTracker(failure_threshold=3, recovery_threshold=1)

    with respx.mock(assert_all_called=True) as mock:
        mock.get("http://127.0.0.1:8000/v1/models").mock(
            return_value=httpx.Response(200, json={"object": "list", "data": []})
        )
        async with httpx.AsyncClient() as client:
            prober = HttpUpstreamProber(client, timeout_seconds=2.0)
            outcome = await prober.probe(model)

    assert outcome.healthy is True
    assert outcome.error is None
    assert outcome.latency_ms >= 0
    assert (
        tracker.record_outcome(model.model_id, HealthStatus.ACTIVE, healthy=outcome.healthy)
        is HealthStatus.ACTIVE
    )


async def test_reg05_probe_with_api_key_ref_never_leaks_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """REG-05: api_key_ref attaches Bearer auth, supports /health fallback, never leaks secret."""
    secret_val = "sk-super-secret-upstream-key-99999"
    monkeypatch.setenv("DEEPSEEK_API_KEY", secret_val)
    model = _make_model(
        model_id="deepseek-chat",
        api_base="https://api.deepseek.com/v1",
        api_key_ref="DEEPSEEK_API_KEY",
    )

    with respx.mock(assert_all_called=True) as mock:
        r_unauth = mock.get("https://api.deepseek.com/v1/models").mock(
            return_value=httpx.Response(401, json={"error": {"message": "invalid key"}})
        )
        async with httpx.AsyncClient() as client:
            prober = HttpUpstreamProber(client, timeout_seconds=2.0)
            out_401 = await prober.probe(model)

        assert r_unauth.calls[0].request.headers["Authorization"] == f"Bearer {secret_val}"
        assert out_401.healthy is False
        assert out_401.error == "http_401"
        assert secret_val not in (out_401.error or "")

    with respx.mock(assert_all_called=True) as mock:
        mock.get("https://api.deepseek.com/v1/models").mock(return_value=httpx.Response(404))
        mock.get("https://api.deepseek.com/health").mock(return_value=httpx.Response(200))
        async with httpx.AsyncClient() as client:
            prober = HttpUpstreamProber(client, timeout_seconds=2.0)
            out_fb = await prober.probe(model)

    assert out_fb.healthy is True
    assert out_fb.error is None

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    async with httpx.AsyncClient() as client:
        prober = HttpUpstreamProber(client, timeout_seconds=2.0)
        out_missing = await prober.probe(model)

    assert out_missing.healthy is False
    assert out_missing.error == "missing_secret_ref:DEEPSEEK_API_KEY"
    assert secret_val not in (out_missing.error or "")


def test_reg05_success_before_threshold_resets_failure_count() -> None:
    """REG-05: success before failure_threshold resets consecutive failure counter."""
    tracker = ModelHealthTracker(failure_threshold=3, recovery_threshold=1)
    mid = "qwen-14b-private"

    assert tracker.record_outcome(mid, HealthStatus.ACTIVE, healthy=False) is HealthStatus.ACTIVE
    assert tracker.record_outcome(mid, HealthStatus.ACTIVE, healthy=False) is HealthStatus.ACTIVE
    assert tracker.record_outcome(mid, HealthStatus.ACTIVE, healthy=True) is HealthStatus.ACTIVE
    assert tracker.record_outcome(mid, HealthStatus.ACTIVE, healthy=False) is HealthStatus.ACTIVE
    assert tracker.record_outcome(mid, HealthStatus.ACTIVE, healthy=False) is HealthStatus.ACTIVE
    assert tracker.record_outcome(mid, HealthStatus.ACTIVE, healthy=False) is HealthStatus.DEGRADED


def test_reg05_recovery_requires_consecutive_successes_when_threshold_gt_one() -> None:
    """REG-05: recovery_threshold=2 requires 2 consecutive successes to recover DEGRADED->ACTIVE."""
    tracker = ModelHealthTracker(failure_threshold=3, recovery_threshold=2)
    mid = "qwen-14b-private"

    assert tracker.record_outcome(mid, HealthStatus.DEGRADED, healthy=True) is HealthStatus.DEGRADED
    assert (
        tracker.record_outcome(mid, HealthStatus.DEGRADED, healthy=False) is HealthStatus.DEGRADED
    )
    assert tracker.record_outcome(mid, HealthStatus.DEGRADED, healthy=True) is HealthStatus.DEGRADED
    assert tracker.record_outcome(mid, HealthStatus.DEGRADED, healthy=True) is HealthStatus.ACTIVE
