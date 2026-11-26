## ADDED Requirements

### Requirement: Async OpenTelemetry and Langfuse Trace Exporters (OBS-05)
The system SHALL provide asynchronous `OtlpHttpTraceExporter` and `LangfuseTraceExporter` implementations of `TraceExporter` enabled via environment configuration, exporting completed request traces in the background without impacting main request latency or availability.

#### Scenario: Export completed trace to OTLP HTTP endpoint
- **GIVEN** `MAAS_OBS_OTLP_ENDPOINT` is configured to an OTLP/HTTP collector URL
- **WHEN** a chat completion request finishes
- **THEN** the gateway asynchronously POSTs an OTLP JSON `resourceSpans` payload containing `trace_id`, `selected_model`, `ttft_ms`, `tpot_ms`, and token counts to the configured endpoint without plaintext secrets

#### Scenario: Export completed trace to Langfuse Ingestion API
- **GIVEN** `MAAS_OBS_LANGFUSE_HOST`, `MAAS_OBS_LANGFUSE_PUBLIC_KEY`, and `MAAS_OBS_LANGFUSE_SECRET_KEY` are configured
- **WHEN** a chat completion request finishes
- **THEN** the gateway asynchronously POSTs a Langfuse batch payload with Basic Auth to `/api/public/ingestion`

#### Scenario: Exporter network failure does not affect main chat response
- **GIVEN** an enabled OTLP or Langfuse exporter whose endpoint returns HTTP `500` or times out
- **WHEN** a client sends a valid chat completion request
- **THEN** the client still receives HTTP `200` with the model response and the local `request_traces` record is persisted normally
