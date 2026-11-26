## 1. 配置与 Exporter 实现（OBS-05）
- [x] 1.1 在 `src/maas_gateway/core/config.py` 与 `.env.example` 新增 `MAAS_OBS_OTLP_*`、`MAAS_OBS_LANGFUSE_*` 与 `MAAS_OBS_EXPORTER_TIMEOUT_SECONDS`。
- [x] 1.2 在 `src/maas_gateway/modules/observability/exporters.py` 实现 `OtlpHttpTraceExporter` 与 `LangfuseTraceExporter`。
- [x] 1.3 在 `src/maas_gateway/main.py` 按配置将启用的 Exporter 注册到 `ObservabilityService`。

## 2. 测试与验证
- [x] 2.1 新增单元测试 `tests/unit/test_trace_exporters.py`（使用 `respx` 验证 OTLP JSON 与 Langfuse Basic Auth 载荷结构及超时异常处理）。
- [x] 2.2 新增集成测试 `tests/integration/test_trace_exporters_api.py`（验证端到端请求触发异步导出，以及导出端点故障时主请求仍返回 `200` 且本地 Trace 正常落盘）。
- [x] 2.3 运行 `ruff check`、`ruff format --check`、`mypy src` 与全量 `pytest`，确保全部通过且覆盖率达标。
