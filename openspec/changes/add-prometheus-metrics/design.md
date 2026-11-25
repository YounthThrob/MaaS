# Design: add-prometheus-metrics

## Context

本设计实现路线图 **2.9 `add-prometheus-metrics`**（PRD `OBS-04`、§5.1，依赖 `2.8`）。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `src/maas_gateway/modules/observability/metrics.py` | `MaasMetrics` 封装独立 `CollectorRegistry` 与 6 个标准 `maas_*` 指标，提供 `record_request()`、`record_upstream_error()`、`record_safety_block()` 与 `render_prometheus() -> tuple[bytes, str]`。 |
| `src/maas_gateway/api/metrics.py` | `GET /metrics` 路由，调用 `app.state.metrics.render_prometheus()` 返回 `Response(content, media_type=content_type)`。 |
| `src/maas_gateway/modules/observability/service.py` & `pipeline/chat.py` & `main.py` | 在 `create_app()` 中初始化 `MaasMetrics` 挂载至 `app.state.metrics` 并注入 `ObservabilityService` / `ChatPipeline`；请求完成与上游失败时记录对应指标。 |

## Decisions

### 决策 1：独立 `CollectorRegistry` 隔离测试与多实例
- 每个 `create_app()` 实例持有独立的 `CollectorRegistry`，避免 `pytest` 中多次调用 `create_app()` 触发 `prometheus_client` 默认全局 `REGISTRY` 的 `ValueError: Duplicated timeseries` 冲突。
