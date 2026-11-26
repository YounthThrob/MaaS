## ADDED Requirements

### Requirement: Gateway Overhead Benchmark and P99 Latency Verification (NFR Gateway Overhead)
The system SHALL provide a repeatable asynchronous benchmark script (`scripts/benchmark_overhead.py`) that exercises the full gateway request pipeline (auth, rate limit, safety guardrails, router, adapter, async billing and observability) against a zero-latency mock upstream and reports `P50`, `P95`, and `P99` `gateway_overhead_ms` against the configurable `30 ms` target.

#### Scenario: Benchmark script measures non-streaming and streaming overhead and reports P50/P95/P99
- **GIVEN** the benchmark runner executes against an in-process gateway with a zero-latency mock upstream
- **WHEN** concurrent non-streaming and SSE streaming chat requests complete
- **THEN** the runner outputs a structured summary with `count`, `errors=0`, `p50_ms`, `p95_ms`, `p99_ms`, and `passed` status for both modes

#### Scenario: Benchmark exits non-zero when P99 exceeds configured threshold
- **GIVEN** a benchmark evaluation with `--max-p99-ms` set lower than observed P99 latency
- **WHEN** the threshold check runs
- **THEN** the report marks `passed=false` and the CLI exits with non-zero status code
