# Design: add-request-trace-recording

## Context

本设计实现路线图 **2.8 `add-request-trace-recording`**（PRD `OBS-02`、`OBS-03`、§5.2，依赖 `2.1`、`2.3`）。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `migrations/versions/0006_create_request_traces.py` | 创建 `request_traces` 表及索引 `(tenant_id, created_at)`、`(selected_model, created_at)`。 |
| `src/maas_gateway/modules/observability/models.py` | `RequestTraceORM`（JSON 列兼容 SQLite 与 PostgreSQL）。 |
| `src/maas_gateway/modules/observability/schemas.py` | `RequestTraceRecord`、`TraceListQuery`、`TraceListResponse`、`StatsOverviewResponse` 及纯函数 `compute_tpot_ms(total_llm_ms, ttft_ms, completion_tokens)`。 |
| `src/maas_gateway/modules/observability/exporters.py` | 预留 `TraceExporter(Protocol)` 接口（供 Phase 3 `3.5` 注册 OTel/Langfuse）。 |
| `src/maas_gateway/modules/observability/repository.py` & `service.py` | `ObservabilityRepository` + `ObservabilityService`（异步 `asyncio.Queue` worker 落盘与旁路导出、`list_traces`、`get_trace`、`get_stats_overview`）。 |
| `src/maas_gateway/api/admin/traces.py` & `api/deps.py` | 新增 `GET /admin/v1/traces`、`GET /admin/v1/traces/{trace_id}`、`GET /admin/v1/stats/overview`。 |
| `src/maas_gateway/pipeline/chat.py` & `main.py` | 精确采集 `gateway_overhead_ms` / `ttft_ms` / `tpot_ms` / `total_latency_ms` 并异步投递 `ObservabilityService`。 |

## Decisions

### 决策 1：默认不落盘 Prompt / Completion 正文
- 遵循 PRD `OBS-03` 与 `AGENTS.md` §5.4，默认只保存结构化元数据、路由依据、Fallback 尝试、耗时与 Token 用量，绝不将明文密钥或未脱敏 PII 落入 `request_traces`。
