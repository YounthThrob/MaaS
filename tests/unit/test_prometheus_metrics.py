"""Unit tests for MaasMetrics Prometheus registry isolation and OBS-04 labels."""

from maas_gateway.modules.observability import MaasMetrics


def test_obs04_prometheus_metrics_names_labels_and_registry_isolation() -> None:
    """OBS-04: all 6 standard maas_* metrics render cleanly with isolated registries."""
    m1 = MaasMetrics()
    m2 = MaasMetrics()

    m1.record_request(
        tenant="ten_a",
        model="qwen-14b",
        status_code=200,
        fallback_used=False,
        ttft_ms=250.0,
        tpot_ms=20.0,
        prompt_tokens=100,
        completion_tokens=40,
    )
    m1.record_upstream_error(model="qwen-14b", error_type="upstream_timeout")
    m1.record_safety_block(tenant="ten_a", rule_type="prompt_injection")

    raw1, content_type = m1.render_prometheus()
    text1 = raw1.decode("utf-8")
    assert "text/plain" in content_type
    assert (
        'maas_requests_total{fallback="false",model="qwen-14b",status="200",tenant="ten_a"} 1.0'
        in text1
    )
    assert 'maas_ttft_seconds_count{model="qwen-14b"} 1.0' in text1
    assert 'maas_tpot_seconds_count{model="qwen-14b"} 1.0' in text1
    assert 'maas_tokens_total{model="qwen-14b",tenant="ten_a",type="prompt"} 100.0' in text1
    assert 'maas_tokens_total{model="qwen-14b",tenant="ten_a",type="completion"} 40.0' in text1
    assert 'maas_safety_blocks_total{rule_type="prompt_injection",tenant="ten_a"} 1.0' in text1
    assert 'maas_upstream_errors_total{error_type="upstream_timeout",model="qwen-14b"} 1.0' in text1
    assert "trace_id" not in text1

    # Isolated CollectorRegistry: m2 must not contain m1's samples
    raw2, _ = m2.render_prometheus()
    assert 'tenant="ten_a"' not in raw2.decode("utf-8")
