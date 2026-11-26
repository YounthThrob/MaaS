## Context
PRD `OBS-05` 要求提供异步导出接口将 Trace 导出至 OpenTelemetry / Langfuse，且导出失败 MUST NOT 影响主请求返回。

## Goals / Non-Goals
- **Goals**：
  - 复用 `httpx.AsyncClient` 直接调用 OTLP/HTTP JSON (`POST <endpoint>/v1/traces`) 与 Langfuse Ingestion API (`POST <host>/api/public/ingestion`)，**无需引入重型 OTel/Langfuse SDK 依赖**（满足 `AGENTS.md §3` 精简依赖约束）。
  - 导出载荷携带 `trace_id`（32 位 hex）、`tenant_id`、`requested_model`、`selected_model`、`route_reason`、`fallback_used`、`ttft_ms`、`tpot_ms`、`gateway_overhead_ms`、`total_latency_ms`、Token 用量与 `status_code`；严禁包含明文 Key 或未脱敏 PII。
  - 显式超时（`MAAS_OBS_EXPORTER_TIMEOUT_SECONDS`，默认 `5.0`），异常在 `ObservabilityService` 异步工作协程中被捕获并记录结构化告警日志，绝不影响主请求返回或数据库落盘。
- **Non-Goals**：
  - 不实现 OTLP gRPC（protobuf）协议；HTTP JSON 为 OpenTelemetry Collector 100% 标准支持且零额外依赖。

## Decisions
1. **配置开关**：
   - `MAAS_OBS_OTLP_ENDPOINT: str = ""`（非空即启用）
   - `MAAS_OBS_OTLP_HEADERS: dict[str, str] = {}`（或 `MAAS_OBS_OTLP_API_KEY: SecretStr`）
   - `MAAS_OBS_LANGFUSE_HOST: str = ""`、`MAAS_OBS_LANGFUSE_PUBLIC_KEY: str = ""`、`MAAS_OBS_LANGFUSE_SECRET_KEY: SecretStr = SecretStr("")`（三者同时非空即启用）
   - `MAAS_OBS_EXPORTER_TIMEOUT_SECONDS: float = 5.0`
2. **故障隔离**：
   - `ObservabilityService._process_record()` 已逐个调用 `exporter.export(record)` 并 `try/except Exception`（`# noqa: BLE001`），保证单个 Exporter 失败不影响其他 Exporter 与数据库写入。
