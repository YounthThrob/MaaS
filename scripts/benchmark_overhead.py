"""Asynchronous gateway overhead benchmark verifying gateway_overhead_ms P99 < 30 ms (NFR)."""

import argparse
import asyncio
import json
import math
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[1]
_ADMIN_TOKEN = "bench-admin-token"  # noqa: S105
_ADMIN_HEADERS = {"Authorization": f"Bearer {_ADMIN_TOKEN}"}

_MOCK_NON_STREAM_BODY = {
    "id": "chatcmpl-bench",
    "object": "chat.completion",
    "created": 1700000000,
    "model": "qwen-14b-private",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "ok"},
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
}

_MOCK_SSE_TEXT = (
    'data: {"id":"chatcmpl-bench-s","object":"chat.completion.chunk","created":1700000000,'
    '"model":"qwen-14b-private","choices":[{"index":0,"delta":{"role":"assistant","content":"ok"},'
    '"finish_reason":null}]}\n\n'
    'data: {"id":"chatcmpl-bench-s","object":"chat.completion.chunk","created":1700000000,'
    '"model":"qwen-14b-private","choices":[{"index":0,"delta":{},"finish_reason":"stop"}],'
    '"usage":{"prompt_tokens":12,"completion_tokens":4,"total_tokens":16}}\n\n'
    "data: [DONE]\n\n"
)


@dataclass(frozen=True)
class BenchmarkModeReport:
    """Latency and throughput metrics for a single mode (non_streaming or streaming)."""

    mode: str
    count: int
    errors: int
    rps: float
    min_ms: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    max_p99_ms: float
    passed: bool


@dataclass(frozen=True)
class BenchmarkReport:
    """Combined benchmark report across non-streaming and SSE streaming paths."""

    non_streaming: BenchmarkModeReport
    streaming: BenchmarkModeReport
    passed: bool

    def to_dict(self) -> dict[str, object]:
        """Serialize report into a JSON-compatible dictionary."""
        return asdict(self)


def compute_percentile(sorted_values: Sequence[float], pct: float) -> float:
    """Compute nearest-rank percentile on a pre-sorted sequence of latencies (ms)."""
    if not sorted_values:
        return 0.0
    rank = max(1, math.ceil((pct / 100.0) * len(sorted_values)))
    idx = min(len(sorted_values) - 1, rank - 1)
    return round(sorted_values[idx], 3)


def summarize_latencies(
    latencies_ms: Sequence[float],
    *,
    mode: str,
    errors: int,
    elapsed_seconds: float,
    max_p99_ms: float,
) -> BenchmarkModeReport:
    """Aggregate raw latency samples into P50/P95/P99 and threshold pass/fail verdict."""
    ordered = sorted(latencies_ms)
    count = len(ordered)
    p50 = compute_percentile(ordered, 50.0)
    p95 = compute_percentile(ordered, 95.0)
    p99 = compute_percentile(ordered, 99.0)
    rps = round(count / max(elapsed_seconds, 1e-6), 2)
    passed = errors == 0 and count > 0 and p99 <= max_p99_ms
    return BenchmarkModeReport(
        mode=mode,
        count=count,
        errors=errors,
        rps=rps,
        min_ms=round(ordered[0], 3) if ordered else 0.0,
        p50_ms=p50,
        p95_ms=p95,
        p99_ms=p99,
        max_ms=round(ordered[-1], 3) if ordered else 0.0,
        max_p99_ms=max_p99_ms,
        passed=passed,
    )


def _zero_latency_upstream(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content.decode("utf-8"))
    if body.get("stream"):
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            text=_MOCK_SSE_TEXT,
        )
    return httpx.Response(200, json=_MOCK_NON_STREAM_BODY)


class _OverheadCollectorExporter:
    """In-memory TraceExporter capturing exact server-side gateway_overhead_ms (OBS-02)."""

    def __init__(self) -> None:
        self.samples_by_trace_id: dict[str, float] = {}

    async def export(self, trace: object) -> None:
        trace_id = getattr(trace, "trace_id", None)
        overhead = getattr(trace, "gateway_overhead_ms", None)
        if isinstance(trace_id, str) and isinstance(overhead, (int, float)):
            self.samples_by_trace_id[trace_id] = float(overhead)


async def _drive_load(
    client: httpx.AsyncClient,
    *,
    api_key: str,
    model: str,
    stream: bool,
    total_requests: int,
    concurrency: int,
    warmup: int,
    max_p99_ms: float,
    collector: _OverheadCollectorExporter | None = None,
) -> BenchmarkModeReport:
    headers = {"Authorization": f"Bearer {api_key}"}
    payload = {
        "model": model,
        "stream": stream,
        "messages": [{"role": "user", "content": "请简要总结本季度运营亮点"}],
    }

    async def _one_call() -> tuple[float, str | None, bool]:
        t0 = time.perf_counter()
        resp = await client.post("/v1/chat/completions", headers=headers, json=payload)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return elapsed_ms, resp.headers.get("X-Maas-Trace-Id"), resp.status_code == 200

    # Warmup phase (excluded from latency stats)
    for _ in range(max(0, warmup)):
        await _one_call()

    sem = asyncio.Semaphore(max(1, concurrency))
    e2e_latencies: list[float] = []
    trace_ids: list[str] = []
    errors = 0

    async def _worker() -> None:
        nonlocal errors
        async with sem:
            ms, trace_id, ok = await _one_call()
            if ok:
                e2e_latencies.append(ms)
                if trace_id is not None:
                    trace_ids.append(trace_id)
            else:
                errors += 1

    wall_start = time.perf_counter()
    await asyncio.gather(*(_worker() for _ in range(total_requests)))
    wall_elapsed = time.perf_counter() - wall_start

    measured = e2e_latencies
    if collector is not None and trace_ids:
        # Wait for async bypass observability queue to flush trace records
        for _ in range(200):
            if all(tid in collector.samples_by_trace_id for tid in trace_ids):
                break
            await asyncio.sleep(0.025)
        server_samples = [
            collector.samples_by_trace_id[tid]
            for tid in trace_ids
            if tid in collector.samples_by_trace_id
        ]
        if server_samples:
            measured = server_samples

    return summarize_latencies(
        measured,
        mode="streaming" if stream else "non_streaming",
        errors=errors,
        elapsed_seconds=wall_elapsed,
        max_p99_ms=max_p99_ms,
    )


async def run_inprocess_benchmark(
    *,
    requests: int = 80,
    concurrency: int = 4,
    warmup: int = 10,
    max_p99_ms: float = 30.0,
) -> BenchmarkReport:
    """Run full-pipeline benchmark against an in-process gateway with zero-latency mock upstream."""
    with tempfile.TemporaryDirectory(prefix="maas_bench_") as tmp_dir:
        db_url = f"sqlite+aiosqlite:///{(Path(tmp_dir) / 'bench.db').as_posix()}"
        cfg = Config(str(REPO_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
        cfg.set_main_option("sqlalchemy.url", db_url)
        await asyncio.to_thread(command.upgrade, cfg, "head")

        app = create_app(
            Settings(
                database_url=db_url,
                admin_master_token=SecretStr(_ADMIN_TOKEN),
                models_config="",
                healthcheck_enabled=False,
                log_level="WARNING",
            )
        )
        mock_http = httpx.AsyncClient(transport=httpx.MockTransport(_zero_latency_upstream))
        async with (
            app.router.lifespan_context(app),
            mock_http,
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://bench",
            ) as client,
        ):
            # Swap upstream httpx client to zero-latency in-memory transport
            app.state.chat_pipeline._http_client = mock_http
            collector = _OverheadCollectorExporter()
            app.state.observability_service.register_exporter(collector)

            await client.post(
                "/admin/v1/models",
                headers=_ADMIN_HEADERS,
                json={
                    "model_id": "bench-qwen-14b",
                    "provider": "vllm",
                    "upstream_model": "Qwen2.5-14B-Instruct-AWQ",
                    "api_base": "http://mock-vllm.local/v1",
                    "context_window": 8192,
                    "max_output_tokens": 2048,
                    "capabilities": {"chat": True, "streaming": True},
                    "input_price_per_1m": "1.0",
                    "output_price_per_1m": "2.0",
                    "deployment_region": "cn-xinjiang-private",
                    "deployment_type": "private_gpu",
                    "compliance_level": "L3_CONFIDENTIAL",
                    "quality_tier": 4,
                    "baseline_ttft_ms": 200,
                },
            )
            t_resp = await client.post(
                "/admin/v1/tenants", headers=_ADMIN_HEADERS, json={"name": "bench-tenant"}
            )
            tenant_id = t_resp.json()["id"]
            await client.put(
                f"/admin/v1/tenants/{tenant_id}/safety-policy",
                headers=_ADMIN_HEADERS,
                json={
                    "pii_action": "mask",
                    "prompt_injection_action": "block",
                    "content_moderation_action": "redact",
                },
            )
            cc_resp = await client.post(
                "/admin/v1/cost-centers",
                headers=_ADMIN_HEADERS,
                json={"tenant_id": tenant_id, "name": "bench-cc"},
            )
            k_resp = await client.post(
                "/admin/v1/keys",
                headers=_ADMIN_HEADERS,
                json={
                    "tenant_id": tenant_id,
                    "cost_center_id": cc_resp.json()["id"],
                    "allowed_models": ["*"],
                    "max_compliance_level": "L3_CONFIDENTIAL",
                    "rpm_limit": 100000,
                    "tpm_limit": 10000000,
                },
            )
            api_key = str(k_resp.json()["api_key"])

            non_stream = await _drive_load(
                client,
                api_key=api_key,
                model="auto",
                stream=False,
                total_requests=requests,
                concurrency=concurrency,
                warmup=warmup,
                max_p99_ms=max_p99_ms,
                collector=collector,
            )
            streaming = await _drive_load(
                client,
                api_key=api_key,
                model="auto",
                stream=True,
                total_requests=requests,
                concurrency=concurrency,
                warmup=warmup,
                max_p99_ms=max_p99_ms,
                collector=collector,
            )
            return BenchmarkReport(
                non_streaming=non_stream,
                streaming=streaming,
                passed=non_stream.passed and streaming.passed,
            )


async def run_external_benchmark(
    *,
    base_url: str,
    api_key: str,
    model: str,
    requests: int = 80,
    concurrency: int = 8,
    warmup: int = 5,
    max_p99_ms: float = 30.0,
) -> BenchmarkReport:
    """Run benchmark against an already-running MaaS Gateway instance."""
    async with httpx.AsyncClient(base_url=base_url, timeout=30.0) as client:
        non_stream = await _drive_load(
            client,
            api_key=api_key,
            model=model,
            stream=False,
            total_requests=requests,
            concurrency=concurrency,
            warmup=warmup,
            max_p99_ms=max_p99_ms,
        )
        streaming = await _drive_load(
            client,
            api_key=api_key,
            model=model,
            stream=True,
            total_requests=requests,
            concurrency=concurrency,
            warmup=warmup,
            max_p99_ms=max_p99_ms,
        )
        return BenchmarkReport(
            non_streaming=non_stream,
            streaming=streaming,
            passed=non_stream.passed and streaming.passed,
        )


def _format_table(report: BenchmarkReport) -> str:
    lines = [
        "MaaS Gateway Overhead Benchmark Report",
        "-" * 88,
        f"{'Mode':<15} {'Count':>6} {'Err':>4} {'RPS':>8} "
        f"{'P50(ms)':>9} {'P95(ms)':>9} {'P99(ms)':>9} {'Limit':>8} {'Pass':>6}",
        "-" * 88,
    ]
    for m in (report.non_streaming, report.streaming):
        lines.append(
            f"{m.mode:<15} {m.count:>6} {m.errors:>4} {m.rps:>8.1f} "
            f"{m.p50_ms:>9.3f} {m.p95_ms:>9.3f} {m.p99_ms:>9.3f} "
            f"{m.max_p99_ms:>8.1f} {'YES' if m.passed else 'NO':>6}"
        )
    lines.append("-" * 88)
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint returning 0 when P99 <= max_p99_ms for both modes, else 1."""
    parser = argparse.ArgumentParser(description="MaaS Gateway overhead benchmark (NFR P99 < 30ms)")
    parser.add_argument("--requests", type=int, default=80, help="Requests per mode")
    parser.add_argument("--concurrency", type=int, default=4, help="Concurrent workers")
    parser.add_argument("--warmup", type=int, default=10, help="Warmup requests per mode")
    parser.add_argument("--max-p99-ms", type=float, default=30.0, help="P99 latency budget in ms")
    parser.add_argument("--base-url", type=str, default="", help="External gateway base URL")
    parser.add_argument("--api-key", type=str, default="", help="Virtual API key for external mode")
    parser.add_argument("--model", type=str, default="auto", help="Target model for external mode")
    parser.add_argument("--json", action="store_true", help="Output structured JSON report")
    args = parser.parse_args(argv)

    if args.base_url:
        report = asyncio.run(
            run_external_benchmark(
                base_url=args.base_url,
                api_key=args.api_key,
                model=args.model,
                requests=args.requests,
                concurrency=args.concurrency,
                warmup=args.warmup,
                max_p99_ms=args.max_p99_ms,
            )
        )
    else:
        report = asyncio.run(
            run_inprocess_benchmark(
                requests=args.requests,
                concurrency=args.concurrency,
                warmup=args.warmup,
                max_p99_ms=args.max_p99_ms,
            )
        )

    if args.json:
        sys.stdout.write(json.dumps(report.to_dict(), indent=2) + "\n")
    else:
        sys.stdout.write(_format_table(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
