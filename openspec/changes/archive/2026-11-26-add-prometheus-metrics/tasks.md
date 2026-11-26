# Tasks

## 1. Prometheus 指标封装与 /metrics 端点

- [x] 1.1 新建 `src/maas_gateway/modules/observability/metrics.py`，使用独立 `CollectorRegistry` 实现 6 个 `maas_*` 指标封装与 `render_prometheus()`。
- [x] 1.2 新建 `src/maas_gateway/api/metrics.py` 暴露 `GET /metrics`，并在 `main.py`、`ObservabilityService` 与 `ChatPipeline` 中完成指标记录接入。

## 2. 单元测试、集成测试与质量门禁

- [x] 2.1 编写单元测试 `tests/unit/test_prometheus_metrics.py`（验证 6 个指标名称、标签、无高基数标签与多实例隔离）与集成测试 `tests/integration/test_metrics_endpoint.py`（覆盖 `test_obs04_metrics_increments_on_chat_and_stream_200` 与 `test_obs04_metrics_records_upstream_errors`）。
- [x] 2.2 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过。
