"""Unit and smoke tests for gateway overhead benchmark script (NFR P99 < 30 ms)."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_benchmark_module() -> ModuleType:
    script_path = REPO_ROOT / "scripts" / "benchmark_overhead.py"
    spec = importlib.util.spec_from_file_location("benchmark_overhead", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_nfr_benchmark_percentile_and_threshold_pass_fail() -> None:
    """NFR: summarize_latencies computes P50/P95/P99 accurately and enforces max_p99_ms."""
    mod = _load_benchmark_module()
    samples = [float(i) for i in range(1, 101)]

    passed = mod.summarize_latencies(
        samples, mode="non_streaming", errors=0, elapsed_seconds=1.0, max_p99_ms=100.0
    )
    assert passed.p50_ms == 50.0
    assert passed.p95_ms == 95.0
    assert passed.p99_ms == 99.0
    assert passed.passed is True

    failed = mod.summarize_latencies(
        samples, mode="non_streaming", errors=0, elapsed_seconds=1.0, max_p99_ms=30.0
    )
    assert failed.passed is False


@pytest.mark.asyncio
async def test_nfr_inprocess_overhead_benchmark_smoke() -> None:
    """NFR: in-process full-pipeline benchmark runs cleanly with zero errors for JSON & SSE."""
    mod = _load_benchmark_module()
    report = await mod.run_inprocess_benchmark(
        requests=16,
        concurrency=4,
        warmup=4,
        max_p99_ms=200.0,  # generous smoke threshold for variable CI runners
    )
    assert report.non_streaming.count == 16
    assert report.non_streaming.errors == 0
    assert report.streaming.count == 16
    assert report.streaming.errors == 0
    assert report.passed is True
