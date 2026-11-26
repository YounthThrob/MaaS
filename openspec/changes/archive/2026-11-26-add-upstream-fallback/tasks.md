# Tasks

## 1. Fallback 配置与契约

- [x] 1.1 在 `src/maas_gateway/core/config.py` 新增 `router_max_fallback_retries: int = 2` 与 `router_explicit_fallback_enabled: bool = False`，同步更新 `.env.example`；在 `src/maas_gateway/modules/router/schemas.py` 新增 `FallbackAttempt` 并在 `RouteDecision` 中暴露有序 `candidates`。
- [x] 1.2 在 `src/maas_gateway/modules/router/service.py` 中支持显式模式可选同合规等级备选链组装。

## 2. Pipeline 非流式与流式首包前 Fallback 引擎

- [x] 2.1 在 `src/maas_gateway/pipeline/chat.py` 中实现可重试错误分类（上游 5xx / 429 / Timeout / HTTPError）与候选重试循环（每次切换重新解析 Adapter 与 `api_key`），支持非流式 `complete()` 与流式建连阶段 `stream_complete()`，并在结果对象中暴露 `fallback_used` 与 `fallback_attempts`。
- [x] 2.2 编写单元测试 `tests/unit/test_pipeline_fallback.py`，覆盖超时切换、5xx/429 切换、400 不重试、重试上限截断与同合规保障。

## 3. 端到端集成测试与全量质量门禁

- [x] 3.1 编写集成测试 `tests/integration/test_upstream_fallback_api.py`，覆盖 `test_rtr03_api_timeout_triggers_fallback_200`、`test_rtr03_api_upstream_400_does_not_fallback`、`test_rtr03_api_all_candidates_failed_returns_502_or_504` 与 `test_rtr03_api_streaming_connect_error_fallbacks_200`。
- [x] 3.2 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过。
