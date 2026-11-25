# Tasks

## 1. 核心基础设施骨架（配置、时钟、日志与异步 DB）

- [ ] 1.1 创建包目录骨架 `src/maas_gateway/__init__.py`、`src/maas_gateway/core/__init__.py`、`src/maas_gateway/api/__init__.py`，并在 `core/config.py` 实现 `Settings(BaseSettings)`（`MAAS_` 前缀，字段与 `.env.example` 对齐，`admin_master_token` 与 `key_hash_salt` 使用 `SecretStr`）；验证：运行 `uv run python -c "from maas_gateway.core.config import Settings; s = Settings(); assert s.port > 0"` 通过
- [ ] 1.2 实现 `src/maas_gateway/core/clock.py`（`Clock` Protocol 与返回 UTC 带时区时间的 `SystemClock`）与 `src/maas_gateway/core/logging.py`（`configure_logging` 配置 `structlog` JSON 输出与 `merge_contextvars`）；验证：编写 `tests/unit/test_core_infra.py` 验证 `Settings` 默认值/环境变量覆盖/`SecretStr` 脱敏、`SystemClock.now().tzinfo == timezone.utc` 及 structlog contextvars 绑定，运行 `uv run pytest tests/unit/test_core_infra.py` 通过
- [ ] 1.3 实现 `src/maas_gateway/core/db.py`（`Base(AsyncAttrs, DeclarativeBase)` 与 `create_engine_and_sessionmaker`，兼容 `sqlite+aiosqlite` 自动建父目录及 `postgresql+asyncpg`）并初始化 `alembic.ini` 与异步 `migrations/`（`env.py`、`script.py.mako`、`versions/.gitkeep`）；验证：编写 `tests/integration/test_db_bootstrap.py` 验证临时 SQLite 异步引擎建连/关闭与 `alembic upgrade head` 执行成功，运行 `uv run pytest tests/integration/test_db_bootstrap.py` 通过

## 2. 统一 OpenAI 错误体系（AGENTS §5.5）

- [ ] 2.1 实现 `src/maas_gateway/core/errors.py`：定义 `MaasError` 基类与标准子类（400/401/402/403/404/429/500/502/504）、OpenAI 错误响应序列化函数以及 `register_exception_handlers(app)`（覆盖 `MaasError`、`RequestValidationError`→400、`StarletteHTTPException`→404/405 等、未预期 `Exception`→500 且屏蔽堆栈与敏感信息）；验证：编写 `tests/unit/test_errors.py` 校验各 `MaasError` 子类状态码、错误码与序列化结构，运行 `uv run pytest tests/unit/test_errors.py` 通过

## 3. 全链路 Trace ID 中间件（OBS-01）

- [ ] 3.1 实现 `src/maas_gateway/api/middleware.py` 中的纯 ASGI `TraceIdMiddleware` 与 `trace_id` 解析工具（优先 W3C `traceparent`，次选 `X-Request-Id` 标准化为 32 位小写十六进制，非法或全零安全回退为新生成 `uuid4().hex`；绑定/清理 structlog contextvars；在 `http.response.start` 注入 `X-Maas-Trace-Id`）；验证：编写 `tests/unit/test_trace_id.py` 测试合法 `traceparent`、大小写/连字符 `X-Request-Id`、优先级及非法/全零回退，运行 `uv run pytest tests/unit/test_trace_id.py` 通过

## 4. 应用工厂、存活端点与端到端集成验证（PRD §5.1 / OBS-01 / AGENTS §5.5）

- [ ] 4.1 实现 `src/maas_gateway/api/health.py`（无认证 `GET /health` 返回 `{"status": "ok"}`）与 `src/maas_gateway/main.py`（`create_app(settings, clock)`、`lifespan` 管理异步 DB 引擎生命周期、注册 `TraceIdMiddleware`、异常处理器与路由）；验证：使用 `httpx.AsyncClient` + `ASGITransport` 启动应用确认 `/health` 返回 200
- [ ] 4.2 编写 `tests/integration/test_gateway_bootstrap.py` 覆盖全部 Spec 验收场景：
  - `test_prd51_health_returns_ok_without_auth`（PRD §5.1：无认证 `GET /health` 返回 200、`{"status": "ok"}` 及 `X-Maas-Trace-Id`）
  - `test_err_not_found_returns_openai_404`（AGENTS §5.5：未注册路径返回 404 OpenAI 错误格式）
  - `test_err_method_not_allowed_returns_openai_405`（AGENTS §5.5：`POST /health` 返回 405 OpenAI 错误格式）
  - `test_err_validation_error_returns_openai_400`（AGENTS §5.5：校验失败返回 400 OpenAI 错误格式与 `param`）
  - `test_err_unhandled_exception_returns_openai_500_without_traceback`（AGENTS §5.5：未预期异常返回 500 且隐藏堆栈）
  - `test_obs01_generates_unique_32hex_trace_id`（OBS-01：自动生成唯一 32 位小写十六进制 `X-Maas-Trace-Id`）
  - `test_obs01_error_responses_include_trace_id_header`（OBS-01：404 与 500 错误响应均携带 `X-Maas-Trace-Id`）
  - `test_obs01_extracts_trace_id_from_valid_traceparent`（OBS-01：合法 `traceparent` 透传）
  - `test_obs01_extracts_and_normalizes_x_request_id`（OBS-01：合法 `X-Request-Id` 透传并小写标准化）
  - `test_obs01_prefers_traceparent_over_x_request_id`（OBS-01：`traceparent` 优先于 `X-Request-Id`）
  - `test_obs01_invalid_or_zero_trace_headers_fallback_to_new_id`（OBS-01：非法/全零追踪头安全回退）
  验证：运行 `uv run pytest tests/integration/test_gateway_bootstrap.py` 全部通过

## 5. 全量质量门禁

- [ ] 5.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过，确认覆盖率 ≥ 80% 且无 lint/类型/测试错误
