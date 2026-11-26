# observability-tracing Specification

## Purpose
提供 MaaS Gateway 全链路追踪标识的基础契约，规范每次请求 32 位十六进制 `trace_id` 的自动生成、上游追踪头透传优先级以及在所有响应头中的统一回写，为后续日志关联与全链路可观测能力提供稳定根标识。

## Requirements

### Requirement: 全局请求 Trace ID 自动生成与响应回写 (OBS-01)

系统 SHALL 在请求未提供有效上游追踪标识时，为每次 HTTP 请求生成全局唯一的 32 位小写十六进制 `trace_id`，并 MUST 在所有响应（包括 2xx 成功响应与 4xx/5xx 错误响应）中写入 `X-Maas-Trace-Id` 响应头。

#### Scenario: 未携带追踪头时自动生成唯一 32 位十六进制 Trace ID
- **GIVEN** 客户端未在请求中携带 `traceparent` 与 `X-Request-Id` 请求头
- **WHEN** 客户端连续发起两次 `GET /health` 请求
- **THEN** 两次响应均包含 `X-Maas-Trace-Id` 响应头，其值均符合 32 位小写十六进制格式 `^[0-9a-f]{32}$`，且两次请求的 `X-Maas-Trace-Id` 互不相同

#### Scenario: 错误响应同样携带 X-Maas-Trace-Id 响应头
- **GIVEN** 客户端未携带追踪请求头
- **WHEN** 客户端请求不存在路径触发 HTTP `404` 或触发 HTTP `500` 内部错误
- **THEN** 网关返回的错误响应仍 MUST 包含符合 `^[0-9a-f]{32}$` 格式的 `X-Maas-Trace-Id` 响应头

### Requirement: 上游追踪头透传与优先级解析 (OBS-01)

系统 SHALL 支持从入站请求的 W3C `traceparent`（格式 `00-<32位十六进制trace-id>-<16位十六进制span-id>-<2位十六进制flags>`）或 `X-Request-Id`（32 位十六进制字符串，支持可选连字符的 UUID 去除连字符后标准化为 32 位小写十六进制）中提取 `trace_id`；当两者均有效时 MUST 优先采用 `traceparent`，当请求头格式非法或全零时 MUST 安全回退为新生成的 `trace_id`。

#### Scenario: 合法 W3C traceparent 透传 trace_id
- **GIVEN** 客户端在请求头中携带合法的 `traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01`
- **WHEN** 客户端发起 `GET /health` 请求
- **THEN** 响应头 `X-Maas-Trace-Id` 的值为 `4bf92f3577b34da6a3ce929d0e0e4736`

#### Scenario: 合法 32 位十六进制 X-Request-Id 透传并标准化为小写
- **GIVEN** 客户端未携带 `traceparent`，但携带 `X-Request-Id: A1B2C3D4E5F60718293A4B5C6D7E8F90`
- **WHEN** 客户端发起 `GET /health` 请求
- **THEN** 响应头 `X-Maas-Trace-Id` 的值为 `a1b2c3d4e5f60718293a4b5c6d7e8f90`

#### Scenario: traceparent 与 X-Request-Id 同时有效时优先使用 traceparent
- **GIVEN** 客户端同时携带合法的 `traceparent: 00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01` 与合法的 `X-Request-Id: a1b2c3d4e5f60718293a4b5c6d7e8f90`
- **WHEN** 客户端发起 `GET /health` 请求
- **THEN** 响应头 `X-Maas-Trace-Id` 采用 `traceparent` 中的值 `4bf92f3577b34da6a3ce929d0e0e4736`

#### Scenario: 非法或全零追踪头安全回退为新生成 Trace ID
- **GIVEN** 客户端携带格式非法的 `traceparent: malformed`、全零 `traceparent: 00-00000000000000000000000000000000-00f067aa0ba902b7-01` 或非 32 位十六进制的 `X-Request-Id: req-not-hex`
- **WHEN** 客户端发起 `GET /health` 请求
- **THEN** 网关不将非法值或全零值透传，而是自动生成新的有效非全零 32 位小写十六进制 `trace_id` 写入 `X-Maas-Trace-Id` 并返回 HTTP `200 OK`

### Requirement: 推理性能指标精确计时与异步 Trace 落盘 (OBS-02, OBS-03)

系统 MUST 为每次对话请求计算 `gateway_overhead_ms`、`ttft_ms`、`tpot_ms`（`(total_llm_ms - ttft_ms) / max(completion_tokens - 1, 1)`）与 `total_latency_ms`，并以异步旁路方式写入 `request_traces`（含 `trace_id`、`tenant_id`、`key_id`、`requested_model`、`selected_model`、`route_reason`、`fallback_used`、`fallback_attempts`、`status_code`、`error_type` 与 Token 用量）；默认不保存明文 Prompt/Completion 正文，且落盘失败 MUST NOT 影响主请求。

#### Scenario: 流式请求精确采集 TTFT 与 TPOT 并写入 request_traces
- **GIVEN** 客户端发起 `stream=true` 对话请求，最终生成 40 个 Token
- **WHEN** 请求完成
- **THEN** `request_traces` 中可按 `trace_id` 查到记录，包含非负且合理的 `gateway_overhead_ms`、`ttft_ms`、`tpot_ms`、`total_latency_ms`、`route_reason` 与 `fallback_used=false`

#### Scenario: Trace 落盘异常不影响主请求返回
- **GIVEN** `ObservabilityRepository.insert_trace` 抛出异常
- **WHEN** 客户端发起对话请求且上游正常响应
- **THEN** 客户端仍收到 HTTP `200 OK` 响应，后台记录结构化错误日志

### Requirement: 控制面 Trace 与统计概览查询 API (OBS-03, PRD §5.2)

系统 SHALL 提供受 Admin Master Token 保护的 `GET /admin/v1/traces`（支持过滤与 `limit` + `cursor` 分页）、`GET /admin/v1/traces/{trace_id}`（不存在返回 `404`）与 `GET /admin/v1/stats/overview`（汇总请求数、错误率、Fallback 率与平均延迟）。

#### Scenario: 管理员按 trace_id 查询详情与分页检索列表
- **GIVEN** 系统已完成多条对话请求并落盘 `request_traces`
- **WHEN** 管理员携带有效 Token 调用 `GET /admin/v1/traces/{trace_id}` 与 `GET /admin/v1/traces?limit=2`
- **THEN** 详情接口返回匹配记录，列表接口返回分页结果，概览接口返回聚合统计指标

### Requirement: Prometheus 核心指标采集与 /metrics 端点暴露 (OBS-04, PRD §5.1)

系统 SHALL 暴露 `GET /metrics` 端点（标准 Prometheus 文本格式），提供以下 6 个低基数标签指标：`maas_requests_total{tenant, model, status, fallback}`、`maas_ttft_seconds{model}`、`maas_tpot_seconds{model}`、`maas_tokens_total{tenant, model, type}`、`maas_safety_blocks_total{tenant, rule_type}` 与 `maas_upstream_errors_total{model, error_type}`；禁止包含 `trace_id` 等高基数标签。

#### Scenario: 对话请求完成后 /metrics 输出递增的请求、延迟与 Token 指标
- **GIVEN** 网关已完成一次非流式或流式 `/v1/chat/completions` 请求
- **WHEN** 运维人员抓取 `GET /metrics`
- **THEN** 返回 HTTP `200 OK` 及 Prometheus 文本格式，包含递增后的 `maas_requests_total`、`maas_ttft_seconds`、`maas_tpot_seconds` 与 `maas_tokens_total`（`type="prompt"` 和 `type="completion"`）

#### Scenario: 上游错误时 maas_upstream_errors_total 递增
- **GIVEN** 上游推理引擎返回超时或 HTTP `503`
- **WHEN** 客户端发起请求失败后运维人员抓取 `GET /metrics`
- **THEN** `maas_upstream_errors_total` 对应 `model` 与 `error_type` 计数递增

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
