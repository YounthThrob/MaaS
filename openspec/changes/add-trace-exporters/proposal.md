# Change: 运维人员可以把 Trace 导出到 OpenTelemetry / Langfuse，从而接入既有观测平台

## Why
Phase 2（2.8）已在 `ObservabilityService` 中预留了 `TraceExporter` Protocol，但尚无面向外部观测平台的具体实现。企业运维与算法团队需要将请求级 Trace（含 `trace_id`、`route_reason`、`ttft_ms`、`tpot_ms`、`fallback_used` 与 Token 用量）异步导出至既有 OpenTelemetry（OTLP/HTTP）或 Langfuse 平台，且导出异常不得影响主链路（PRD `OBS-05`）。

## What Changes
- 在 `src/maas_gateway/modules/observability/exporters.py` 实现两个零新增第三方依赖的异步 `TraceExporter`：
  - `OtlpHttpTraceExporter`：将 `RequestTraceRecord` 转换为标准 OTLP/HTTP JSON (`resourceSpans`) 推送至 `MAAS_OBS_OTLP_ENDPOINT`（支持自定义认证头）；
  - `LangfuseTraceExporter`：将 `RequestTraceRecord` 转换为 Langfuse Ingestion API (`/api/public/ingestion`) `trace-create` + `generation-create` 批次事件，使用 Basic Auth (`public_key:secret_key`) 推送至 `MAAS_OBS_LANGFUSE_HOST`。
- 在 `core/config.py` 与 `.env.example` 新增 `MAAS_OBS_OTLP_*` 与 `MAAS_OBS_LANGFUSE_*` 配置（密钥使用 `SecretStr`）。
- 在 `main.py` lifespan 中按配置自动装配启用的 Exporter 列表至 `ObservabilityService`，复用全局 `httpx.AsyncClient` 且设置独立显式超时。

## Impact
- Affected specs: `observability-tracing`
- Affected code:
  - `src/maas_gateway/core/config.py` & `.env.example`
  - `src/maas_gateway/modules/observability/exporters.py`
  - `src/maas_gateway/main.py`
  - `tests/unit/test_trace_exporters.py` & `tests/integration/test_trace_exporters_api.py`
