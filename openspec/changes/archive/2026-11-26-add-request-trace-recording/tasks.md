# Tasks

## 1. Trace 数据表、计时逻辑与异步 ObservabilityService

- [x] 1.1 新增 Alembic 迁移 `migrations/versions/0006_create_request_traces.py`、`models.py`、`schemas.py`（含 `compute_tpot_ms()`）与 `exporters.py`（预留 `TraceExporter` 协议）。
- [x] 1.2 实现 `ObservabilityRepository` 与 `ObservabilityService`（异步队列 worker、`enqueue_trace()`、`start()`、`stop()`、`flush()`、`get_trace()`、`list_traces()`、`get_stats_overview()`）。
- [x] 1.3 编写单元测试 `tests/unit/test_observability_timing.py`，覆盖 `test_obs02_tpot_and_latency_computation` 与 `test_obs03_trace_queue_error_isolation`。

## 2. Pipeline 埋点、Admin Traces API 与集成验证

- [x] 2.1 在 `ChatPipeline` 与 `main.py` 中接入阶段计时与异步 Trace 投递（覆盖成功、Fallback 与异常路径）。
- [x] 2.2 新增 `src/maas_gateway/api/admin/traces.py`（`GET /admin/v1/traces`、`GET /admin/v1/traces/{trace_id}`、`GET /admin/v1/stats/overview`）并挂载至 `admin_router`。
- [x] 2.3 编写集成测试 `tests/integration/test_request_traces_api.py`，覆盖 `test_obs02_streaming_records_ttft_tpot_and_trace_detail_200`、`test_obs03_traces_pagination_and_stats_overview_200`、`test_obs03_missing_trace_returns_404` 与 `test_obs03_trace_write_failure_does_not_affect_chat`。
- [x] 2.4 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过。
