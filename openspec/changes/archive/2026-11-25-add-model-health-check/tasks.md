# Tasks

## 1. 健康检查配置与契约定义

- [x] 1.1 在 `src/maas_gateway/core/config.py` 的 `Settings` 中新增 `MAAS_HEALTHCHECK_ENABLED`、`MAAS_HEALTHCHECK_INTERVAL_SECONDS`、`MAAS_HEALTHCHECK_TIMEOUT_SECONDS`、`MAAS_HEALTHCHECK_FAILURE_THRESHOLD`、`MAAS_HEALTHCHECK_RECOVERY_THRESHOLD`、`MAAS_HEALTHCHECK_CONCURRENCY` 及范围校验，并同步更新 `.env.example`（验证：单元测试校验默认值、环境变量覆写及非法阈值报错）
- [x] 1.2 在 `src/maas_gateway/modules/registry/schemas.py` 中新增不可变响应模型 `ModelHealthCheckResult`（验证：`uv run mypy src` 类型检查通过）
- [x] 1.3 编写配置与契约单元测试 `tests/unit/test_registry_health_config.py`（含 `test_reg05_healthcheck_settings_defaults_and_validation`）（验证：`uv run pytest tests/unit/test_registry_health_config.py` 全绿）

## 2. 上游探测执行器与熔断状态机

- [x] 2.1 在 `src/maas_gateway/modules/registry/health.py` 中定义 `UpstreamProber` 协议与 `HttpUpstreamProber` 实现：优先 `GET {api_base}/models`，`404` 且以 `/v1` 结尾时回退 `GET {root}/health`，解析 `api_key_ref` 附加 Bearer 头，显式设置 `httpx.Timeout`，对超时/连接错误/非 `2xx`/缺失环境变量返回脱敏错误且日志严禁输出明文密钥（验证：通过 `respx` 模拟各类响应确认返回值与日志脱敏）
- [x] 2.2 在 `src/maas_gateway/modules/registry/health.py` 中实现 `ModelHealthTracker`（维护每模型连续失败与连续成功计数、未达阈值前成功清零、熔断/恢复阈值判定及手动变更后的计数重置）（验证：状态机单测覆盖所有转移分支）
- [x] 2.3 编写探测执行器与状态机单元测试 `tests/unit/test_registry_health.py`，覆盖 `test_reg05_healthy_upstream_keeps_active`、`test_reg05_probe_with_api_key_ref_never_leaks_secret`（含 `/health` 回退与缺失环境变量用例）、`test_reg05_success_before_threshold_resets_failure_count`、`test_reg05_recovery_requires_consecutive_successes_when_threshold_gt_one`（验证：`uv run pytest tests/unit/test_registry_health.py` 全绿）

## 3. 注册表条件写库、快照刷新与后台周期任务

- [x] 3.1 在 `src/maas_gateway/modules/registry/repository.py` 中新增 `update_health_status_if_eligible()`（`WHERE model_id = :id AND health_status != 'disabled'`），并在 `src/maas_gateway/modules/registry/service.py` 中新增 `apply_health_status()`（复用 `_write_lock` 提交事务并原子刷新只读快照，无状态变化时不写库）（验证：集成测试断言 DB 与快照状态同步且不覆盖 `disabled`）
- [x] 3.2 在 `src/maas_gateway/modules/registry/health.py` 中实现 `ModelHealthChecker`（`check_model()`、`run_once()`、`start()`、`stop()`），使用 `asyncio.Semaphore` 控制并发、`return_exceptions=True` 隔离单点异常、跳过 `disabled` 模型并记录结构化状态变更日志（验证：集成测试驱动 `run_once()` 与启停任务无残留协程）
- [x] 3.3 在 `src/maas_gateway/main.py` 的 `lifespan` 中复用/管理全局 `httpx.AsyncClient`、挂载 `app.state.health_checker`，按 `settings.healthcheck_enabled` 启停后台周期探测任务（验证：通过 FastAPI `TestClient`/ASGI lifespan 启动与关闭测试确认后台任务优雅退出）
- [x] 3.4 编写周期探测、熔断恢复与状态保护集成测试 `tests/integration/test_model_health_check.py`，使用临时 SQLite + `respx` 覆盖 `test_reg05_consecutive_timeouts_trip_circuit_to_degraded`、`test_reg05_degraded_model_recovers_to_active_on_success`、`test_reg05_single_model_probe_error_does_not_block_others`、`test_reg05_periodic_probe_skips_disabled_model`、`test_reg05_in_flight_probe_does_not_overwrite_disabled_or_deleted_model`（验证：`uv run pytest tests/integration/test_model_health_check.py` 全绿）

## 4. 控制面手动健康检查接口

- [x] 4.1 在 `src/maas_gateway/api/deps.py` 中新增 `get_health_checker` 依赖，在 `src/maas_gateway/api/admin/models.py` 中新增 `POST /{model_id}/healthcheck` 路由（受 `require_admin` 保护，委托 `ModelHealthChecker.check_model()`，不存在返回 `404 model_not_found`，响应头携带 `X-Maas-Trace-Id`）（验证：路由层零业务逻辑，OpenAPI schema 正确生成）
- [x] 4.2 在 `tests/integration/test_admin_model_healthcheck_api.py` 中编写控制面手动探测集成测试，覆盖 `test_reg05_admin_manual_healthcheck_returns_200_and_updates_status`、`test_reg05_admin_manual_healthcheck_keeps_disabled_status`、`test_reg05_admin_manual_healthcheck_missing_model_returns_404`、`test_reg05_admin_manual_healthcheck_unauthorized_returns_401`（验证：`uv run pytest tests/integration/test_admin_model_healthcheck_api.py` 全绿）

## 5. 全量质量门禁验证

- [x] 5.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过（验证：lint、格式、strict 类型检查、全部单元与集成测试及覆盖率门槛全部绿灯）
