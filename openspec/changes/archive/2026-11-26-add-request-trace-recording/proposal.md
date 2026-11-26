# Proposal: 运维人员可以按 `trace_id` 查询请求全链路详情，从而快速定位慢请求和故障

## Why

作为**运维人员**，我希望网关对每次数据面对话请求精确测量 `gateway_overhead_ms`、`ttft_ms`、`tpot_ms` 与 `total_latency_ms`，以异步旁路方式将全链路详情（路由决策、Fallback 尝试、状态码、错误类型、Token 用量与各阶段耗时）持久化到 `request_traces` 表，并提供控制面查询与统计接口（`GET /admin/v1/traces`、`GET /admin/v1/traces/{trace_id}`、`GET /admin/v1/stats/overview`），从而凭借客户端拿到的 `X-Maas-Trace-Id` 在秒级内定位慢请求与上游故障。

`1.1` 已建立 `trace_id` 生成与响应头透传，`2.1`–`2.3` 已产生 `route_reason` 与 `fallback_attempts`，但尚未建立 `observability-tracing` 持久化与查询能力。本 Change 落地 **PRD `OBS-02`、`OBS-03` 及 §5.2 Observability 端点**，路线图编号 **2.8**（依赖 `2.1`、`2.3`）。

## What Changes

- **新建 `observability-tracing` 模块（`src/maas_gateway/modules/observability/`）**：
  - Alembic 迁移与 ORM：创建 `request_traces` 表（`trace_id` 主键、`tenant_id`、`key_id`、`requested_model`、`selected_model`、`route_reason`、`fallback_used`、`fallback_attempts`、`safety_events`、`gateway_overhead_ms`、`ttft_ms`、`tpot_ms`、`total_latency_ms`、`prompt_tokens`、`completion_tokens`、`status_code`、`error_type`、`created_at`）；默认不落盘原始 Prompt/Completion 正文，杜绝明文密钥与未脱敏 PII 泄露。
  - 精确耗时计算：在 `ChatPipeline` 中使用 `time.perf_counter()` 测量 `gateway_overhead_ms`、`ttft_ms`（首个有效输出 Token 或非流式响应返回耗时）、`tpot_ms = (total_llm_ms - ttft_ms) / max(completion_tokens - 1, 1)`、`total_latency_ms`。
  - 异步旁路落盘（`ObservabilityService`）：基于 `asyncio.Queue` 后台 worker 写入 `request_traces` 并预留 `TraceExporter` 协议扩展点（供 Phase 3 `3.5` 接入 OpenTelemetry/Langfuse）；写库失败仅记日志，MUST NOT 影响主请求。
- **控制面 Trace 与概览查询 API（PRD §5.2）**：
  - `GET /admin/v1/traces`（支持按 `tenant_id`、`selected_model`、`status_code`、`fallback_used`、`start_time`、`end_time` 过滤与 `limit` + `cursor` 分页）。
  - `GET /admin/v1/traces/{trace_id}`（按 `trace_id` 查询单条详情，不存在返回 404）。
  - `GET /admin/v1/stats/overview`（返回请求总数、错误率、Fallback 率、平均 TTFT / TPOT / 网关开销与 Token 总量）。

## Capabilities

### New Capabilities
- 无（扩展既有 `observability-tracing` 能力）。

### Modified Capabilities
- `observability-tracing`: 新增全链路推理性能计时、异步旁路 `request_traces` 持久化与控制面 Trace/概览查询接口。

## Out of Scope
- Prometheus `/metrics` 指标暴露（归属 `2.9 add-prometheus-metrics`）。
- OpenTelemetry / Langfuse 外部导出器实现（归属 `3.5 add-trace-exporters`）。

## Impact
- **对外 API**：新增 `GET /admin/v1/traces`、`GET /admin/v1/traces/{trace_id}`、`GET /admin/v1/stats/overview`。
- **数据库 Schema**：新增 Alembic 迁移创建 `request_traces` 表。
- **热路径开销**：纯内存计时 + 异步入队，延迟增量 < 0.1 ms。
