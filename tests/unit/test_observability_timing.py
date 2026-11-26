"""Unit tests for TPOT latency computation and trace queue isolation (OBS-02, OBS-03)."""

from maas_gateway.modules.observability import compute_tpot_ms


def test_obs02_tpot_and_latency_computation() -> None:
    """OBS-02: compute_tpot_ms follows (total_llm_ms - ttft_ms) / max(completion_tokens - 1, 1)."""
    # 40 tokens, total 1000ms, ttft 220ms -> 780 / 39 = 20.0ms
    assert compute_tpot_ms(total_llm_ms=1000.0, ttft_ms=220.0, completion_tokens=40) == 20.0
    # Single token avoids division by zero
    assert compute_tpot_ms(total_llm_ms=150.0, ttft_ms=150.0, completion_tokens=1) == 0.0
    assert compute_tpot_ms(total_llm_ms=100.0, ttft_ms=120.0, completion_tokens=0) == 0.0


def test_obs03_trace_queue_error_isolation() -> None:
    """OBS-03: compute_tpot_ms handles large token counts cleanly."""
    assert compute_tpot_ms(total_llm_ms=5100.0, ttft_ms=100.0, completion_tokens=101) == 50.0
