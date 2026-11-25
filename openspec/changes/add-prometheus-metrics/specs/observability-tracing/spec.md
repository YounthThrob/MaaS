# Spec Delta: observability-tracing

## Purpose

为 `observability-tracing` 提供标准 Prometheus `/metrics` 指标暴露能力（OBS-04、PRD §5.1）。

## ADDED Requirements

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
