# Tasks

## 1. 配置、错误模型与流式 Schema 扩展

- [ ] 1.1 在 `src/maas_gateway/core/config.py` 新增 `MAAS_UPSTREAM_STREAM_READ_TIMEOUT`（默认 `120.0`），并同步更新 `.env.example`；验证方式：检查 `Settings()` 默认值与环境变量覆盖加载正确且 `mypy src` 无类型错误。
- [ ] 1.2 在 `src/maas_gateway/core/errors.py` 确认/补充 `StreamingNotSupportedError`（HTTP `400`，`type="invalid_request_error"`，`code="streaming_not_supported"`）与 `to_openai_error_payload()` 辅助方法，在 `src/maas_gateway/modules/adapters/schemas.py` 中补充 `ChatCompletionRequest.stream_options` 类型定义与 `StreamUsageSummary` DTO；验证方式：编写并运行单元测试验证错误序列化结构与 DTO 校验通过。

## 2. SSE 零缓冲解析、Usage 估算与 Adapter 流式适配

- [ ] 2.1 新增 `src/maas_gateway/modules/adapters/streaming.py`，实现零缓冲 SSE 帧解析器 `iter_sse_frames()`（忽略 `:` 注释行、按空行立即产出单事件、识别 `[DONE]`）、SSE 错误帧编码器及轻量字符启发式 Token 估算函数 `estimate_tokens()`；验证方式：运行 `tests/unit/test_streaming_utils.py` 验证多帧解析、跨行事件与启发式估算结果非负且稳定。
- [ ] 2.2 扩展 `src/maas_gateway/modules/adapters/base.py`（`ChatAdapter.normalize_stream_chunk`）与 `src/maas_gateway/modules/adapters/openai_compat.py`：在 `build_request()` 中为 `stream=True` 自动注入 `stream_options.include_usage=True`（保留已有 `stream_options` 字段），并实现 `normalize_stream_chunk()` 规范化 `model` 字段为网关 `model_id` 且提取 `usage` 与 delta 文本长度；验证方式：运行 `uv run pytest tests/unit/test_adapter_streaming.py` 通过。
- [ ] 2.3 在 `tests/unit/test_adapter_streaming.py` 编写针对 `ADP-06` 适配逻辑的单元测试，覆盖 `test_adp06_injects_stream_options_include_usage`、`test_adp06_preserves_existing_stream_options_fields` 与 `test_adp06_missing_usage_estimates_tokens` 估算分支；验证方式：运行 `uv run pytest tests/unit/test_adapter_streaming.py` 全部通过。

## 3. 对话管道流式分支与断连取消机制

- [ ] 3.1 在 `src/maas_gateway/pipeline/chat.py` 抽取模型解析与授权/可用性校验公共方法，移除 `1.6` 中对 `stream=True` 的固定拒答，新增 `stream_complete()` 与 `ChatStreamResult`：校验 `capabilities.streaming`（`False` 抛 `StreamingNotSupportedError`）、在返回生成器前完成 `client.send(req, stream=True)` 上游握手并映射建连前错误（`502`/`504`/`400`）；验证方式：运行 `uv run pytest tests/unit/test_pipeline_streaming.py` 验证建连握手与能力拦截。
- [ ] 3.2 在 `pipeline/chat.py` 流式生成器中实现零缓冲逐帧转发、双重客户端断连检测（`is_disconnected()` + `CancelledError`/`GeneratorExit`）、流中上游异常捕获与 SSE 错误帧安全收尾、`finally` 无条件 `await upstream_resp.aclose()` 以及流结束时产出 `StreamUsageSummary`（缺失 `usage` 时估算并置 `is_estimated=True`）触发可选完成回调；验证方式：运行 `uv run pytest tests/unit/test_pipeline_streaming.py` 验证 `aclose()` 调用与回调摘要。
- [ ] 3.3 在 `tests/unit/test_pipeline_streaming.py` 编写单元测试覆盖 `test_adp06_model_without_streaming_returns_400`、`test_nfr_streaming_client_disconnect_closes_upstream`（断言上游 `aclose()` 被调用且停止消费后续帧）与 `test_adp06_mid_stream_upstream_error_emits_sse_error_and_closes`；验证方式：运行 `uv run pytest tests/unit/test_pipeline_streaming.py` 全部通过。

## 4. API 路由接入与端到端集成测试

- [ ] 4.1 更新 `src/maas_gateway/api/v1/chat.py`：当 `body.stream` 为 `True` 时注入 FastAPI `Request` 调用 `pipeline.stream_complete(..., is_disconnected=request.is_disconnected)` 并返回 `StreamingResponse`（`media_type="text/event-stream; charset=utf-8"`，附带 `Cache-Control: no-cache`、`X-Accel-Buffering: no` 与 `X-Maas-*` 响应头），同时保持 `stream=False` 非流式路径行为完全不变；验证方式：启动测试客户端验证流式与非流式路由分流正确。
- [ ] 4.2 在 `tests/integration/test_chat_streaming.py` 使用临时 SQLite + `respx` 编写全场景集成测试，逐一覆盖 spec 全部 Scenario：`test_adp06_sse_streaming_chunks_and_headers`、`test_adp06_sse_streaming_no_secret_leak`、`test_adp06_injects_stream_options_include_usage`、`test_adp06_preserves_existing_stream_options_fields`、`test_adp06_missing_usage_estimates_tokens`、`test_adp06_model_without_streaming_returns_400`、`test_nfr_streaming_client_disconnect_closes_upstream`、`test_adp06_pre_stream_upstream_5xx_and_timeout_errors`、`test_adp06_mid_stream_upstream_error_emits_sse_error_and_closes`；验证方式：运行 `uv run pytest tests/integration/test_chat_streaming.py` 全部通过。

## 5. 全量质量检查与回归验证

- [ ] 5.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过，确认无 lint/格式/类型错误且全量测试与覆盖率达标。
