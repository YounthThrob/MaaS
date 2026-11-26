# Proposal: 运维人员可以通过 `/metrics` 采集网关指标，从而在 Grafana 中监控 SLA

## Why

作为**运维人员**，我希望网关暴露标准 Prometheus `/metrics` 端点，实时输出请求总数、TTFT/TPOT 延迟直方图、Token 消耗总量、安全拦截计数与上游错误计数，且严格避免高基数标签（禁止将 `trace_id` 或用户输入作为标签），从而直接对接 Prometheus + Grafana 监控企业级 SLA。

`2.8` 已在请求链路中精确采集各阶段耗时、Token 用量与错误类型。本 Change 落地 **PRD `OBS-04` 与 §5.1 `GET /metrics`**，路线图编号 **2.9**（依赖 `2.8`）。

## What Changes

- **Prometheus 指标注册器（`src/maas_gateway/modules/observability/metrics.py`）**：使用已锁定的 `prometheus-client` 注册独立 `CollectorRegistry`（避免多 `create_app()` 测试实例间全局注册冲突），严格按 PRD `OBS-04` 定义 6 个指标：
  - `maas_requests_total{tenant, model, status, fallback}`（Counter）
  - `maas_ttft_seconds{model}`（Histogram）
  - `maas_tpot_seconds{model}`（Histogram）
  - `maas_tokens_total{tenant, model, type}`（Counter，`type` 为 `prompt` | `completion`）
  - `maas_safety_blocks_total{tenant, rule_type}`（Counter，供 Phase 3 Safety Layer 直接调用）
  - `maas_upstream_errors_total{model, error_type}`（Counter）
- **暴露 `GET /metrics` 端点**：在 `api/metrics.py` 中暴露标准 Prometheus text exposition 格式（`text/plain; version=0.0.4; charset=utf-8`）。
- **接入 `ChatPipeline` 与 `ObservabilityService`**：每次请求完成或上游出错时同步更新进程内原子计数器（纳秒级内存操作，零阻塞 IO）。

## Capabilities

### New Capabilities
- 无。

### Modified Capabilities
- `observability-tracing`: 新增标准 Prometheus 6 大核心指标采集与 `GET /metrics` 暴露端点。

## Out of Scope
- Grafana Dashboard JSON 模板（归属 Phase 3 `3.7` 生产部署编排）。

## Impact
- **对外 API**：新增 `GET /metrics`（无需虚拟 Key 鉴权，便于集群内 Prometheus 抓取）。
- **数据库 Schema**：无。
- **新增依赖**：无（`prometheus-client` 已在 `pyproject.toml` 锁定）。
