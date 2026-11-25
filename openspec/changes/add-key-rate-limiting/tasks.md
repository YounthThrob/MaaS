# Tasks

## 1. 错误类型与限流配置

- [ ] 1.1 在 `src/maas_gateway/core/errors.py` 中扩展 `MaasError` 支持可选响应头 `headers: dict[str, str] | None`，新增 `RateLimitExceededError`（HTTP `429`、`error.type="rate_limit_error"`、`error.code="rate_limit_exceeded"`、自动附带正整数秒 `Retry-After` 头），并更新全局异常处理器透传 `exc.headers`（验证：单元测试校验 429 OpenAI 错误 JSON 格式及 `Retry-After` / `X-Maas-Trace-Id` 响应头）
- [ ] 1.2 在 `src/maas_gateway/core/config.py` 中新增限流配置项（`rate_limit_backend`、`rate_limit_window_seconds`、`default_rpm_limit`、`default_tpm_limit`）并同步更新 `.env.example`（验证：通过环境变量加载测试 `Settings()` 默认值与覆盖行为，且未支持的后端在启动校验时抛出明确异常）
- [ ] 1.3 编写单元测试 `tests/unit/test_rate_limit_errors_and_config.py`，验证 `RateLimitExceededError` 序列化、`Retry-After` 最小值为 `1` 及限流配置解析（验证：`uv run pytest tests/unit/test_rate_limit_errors_and_config.py` 通过）

## 2. RateLimiter 协议与进程内滑动窗口实现

- [ ] 2.1 在 `src/maas_gateway/modules/gateway/rate_limiter.py` 中定义 `RateLimitReservation`、`RateLimiter` 异步 `Protocol` 以及轻量启发式 Token 估算函数 `estimate_request_tokens()` / `estimate_text_tokens()`（验证：通过 `uv run mypy src` 严格类型检查）
- [ ] 2.2 在 `src/maas_gateway/modules/gateway/rate_limiter.py` 中实现 `InMemorySlidingWindowRateLimiter`：基于可注入 `Clock` 的 60 秒精确滑动窗口、异步锁原子预检（RPM + 预估 TPM 同时通过才写入）、完工按实际 `usage` 修正 TPM、失败回滚 TPM 预占、精确 `Retry-After` 计算及空桶惰性回收（验证：通过单元测试验证算法精度与并发安全）
- [ ] 2.3 编写单元测试 `tests/unit/test_in_memory_rate_limiter.py`，使用 `FakeClock` 验证滑动窗口边界恢复（`test_gw04_rpm_window_recovers_after_60s`）、并发原子性、TPM 预占修正与回滚、启发式 Token 估算及多 Key 隔离（验证：`uv run pytest tests/unit/test_in_memory_rate_limiter.py` 通过）

## 3. GatewayService 限流入口与对话管道集成

- [ ] 3.1 在 `src/maas_gateway/modules/gateway/service.py` 中集成 `RateLimiter`，提供 `check_and_reserve_rate_limit(...)`、`record_token_usage(...)`、`release_token_reservation(...)` 公开方法，并在超限时通过 `structlog` 记录结构化限流事件（含 `trace_id`、`tenant_id`、`key_id`、`limit_type`、`limit`、`retry_after`，不含明文 Key）；在 `src/maas_gateway/main.py` lifespan 中初始化限流器并注入 `GatewayService`（验证：应用工厂 `create_app()` 启动正常且满足分层依赖规则）
- [ ] 3.2 在 `src/maas_gateway/pipeline/chat.py` 中接入限流预检与完工记账：在鉴权与模型授权之后、调用上游之前执行 RPM/TPM 预检；非流式响应完成后及流式响应 `finally` 中按实际 `usage.total_tokens`（或缺失时的启发式估算）记账；上游报错/超时时释放 TPM 预占（验证：集成测试验证非流式、流式及上游异常路径）
- [ ] 3.3 编写集成测试 `tests/integration/test_key_rate_limiting.py`（SQLite + `respx` + `FakeClock`），覆盖 `specs/api-gateway/spec.md` 全部 9 个验收场景：
  - `test_gw04_rpm_limit_exceeded_returns_429_with_retry_after`（RPM 超限返回 429、`Retry-After`、`X-Maas-Trace-Id` 且不调用上游）
  - `test_gw04_rpm_window_recovers_after_60s`（60 秒窗口滑出后恢复 200）
  - `test_gw04_tpm_limit_exceeded_after_actual_usage`（累计实际 `usage.total_tokens` 触发后续请求 429）
  - `test_gw04_tpm_single_request_estimate_exceeds_limit`（单次请求预估输入超 `tpm_limit` 直接 429）
  - `test_gw04_tpm_fallback_heuristic_when_usage_missing`（上游缺失 `usage` 时按启发式估算记账并触发 429）
  - `test_gw04_tpm_reject_preserves_rpm_and_upstream_error_releases_tpm`（TPM 拒答不消耗 RPM，上游 502 不虚耗 TPM）
  - `test_gw04_rate_limit_isolated_across_virtual_keys`（不同租户/虚拟 Key 限流计数隔离）
  - `test_gw04_unlimited_key_passes_without_429`（未配置上下限的虚拟 Key 正常放行）
  - `test_gw04_invalid_key_returns_401_before_rate_limit`（无效/吊销 Key 优先返回 401 且不计入限流）
  （验证：`uv run pytest tests/integration/test_key_rate_limiting.py` 全部通过）

## 4. 全量质量检查

- [ ] 4.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过，确认新增与存量测试全绿且覆盖率达标（验证：命令退出码为 `0`）
