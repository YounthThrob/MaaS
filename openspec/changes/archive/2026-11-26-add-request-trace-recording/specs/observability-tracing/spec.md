# Spec Delta: observability-tracing

## Purpose

为 `observability-tracing` 增加请求级推理性能计时（`gateway_overhead_ms`、`ttft_ms`、`tpot_ms`、`total_latency_ms`）、异步旁路 `request_traces` 持久化与控制面查询接口（OBS-02、OBS-03、PRD §5.2）。

## ADDED Requirements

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
