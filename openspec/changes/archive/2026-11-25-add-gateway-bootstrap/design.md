# Design: 网关基础骨架与全链路 Trace ID（add-gateway-bootstrap）

## Context

本变更对应路线图 `1.1`，动因与范围见 [proposal.md](./proposal.md)。当前仓库仅包含 `pyproject.toml`、`.env.example` 与规范文档，尚无 `src/maas_gateway/` 源码及 `migrations/` 目录。

本设计严格遵守 `AGENTS.md`（分层依赖、全异步、mypy strict、ruff、OpenAI 错误格式）及 `openspec/roadmap.md` 中「Phase 1 跨 Change 共享设计约定」第 1、2 条，为 1.2～1.11 提供稳定、无冲突的基础接口。

## Goals / Non-Goals

**Goals:**
- 建立 `create_app()` 应用工厂与异步 `lifespan`，支持生产启动与测试隔离实例化。
- 建立 `core/` 横切基础设施：`Settings`、`Clock`、`MaasError` 层级与全局异常处理器、`structlog` JSON 日志、SQLAlchemy 2.0 异步 Engine/Session 工厂。
- 初始化异步 Alembic 迁移框架（同时兼容 SQLite 与 PostgreSQL）。
- 实现纯 ASGI 的 `TraceIdMiddleware`，确保全链路 32 位十六进制 `trace_id` 注入响应头与日志上下文，且零缓冲不阻碍后续 SSE 流式传输。
- 暴露 `GET /health` 存活检查端点。

**Non-Goals:**
- 不创建任何业务表或业务模块代码（`modules/*`、`pipeline/*`、`api/v1/*`、`api/admin/*` 均留待后续 Change）。
- 不在 lifespan 中创建上游 `httpx.AsyncClient` 连接池（由 1.6 建立）或加载 `config/models.yaml`（由 1.2 建立）。
- 不实现认证鉴权依赖（由 1.3 / 1.5 建立）。

## Code Layout & Layering

严格遵守 `AGENTS.md` §4 分层规则：`api → core`，`core` 禁止 import 任何 `api`/`modules`/`pipeline`：

```text
alembic.ini                               # Alembic 入口配置
migrations/
├── env.py                                # 异步迁移环境（读取 core.config.Settings 与 core.db.Base.metadata）
├── script.py.mako                        # 迁移脚本模板
└── versions/.gitkeep                     # 迁移版本目录占位
src/maas_gateway/
├── __init__.py                           # 包版本与导出
├── main.py                               # create_app(settings, clock) + lifespan + 默认 app 实例
├── core/
│   ├── __init__.py
│   ├── config.py                         # Settings(BaseSettings), env_prefix="MAAS_"
│   ├── clock.py                          # Clock Protocol + SystemClock (UTC)
│   ├── errors.py                         # MaasError 层级 + OpenAI 错误序列化 + 全局异常处理器注册
│   ├── logging.py                        # structlog JSON 日志配置
│   └── db.py                             # Base(AsyncAttrs, DeclarativeBase) + AsyncEngine / async_sessionmaker
└── api/
    ├── __init__.py
    ├── middleware.py                     # TraceIdMiddleware（纯 ASGI 中间件）
    └── health.py                         # GET /health 路由
```

**应用状态挂载（`app.state`）**：
- `app.state.settings: Settings`
- `app.state.clock: Clock`
- `app.state.db_engine: AsyncEngine`
- `app.state.session_factory: async_sessionmaker[AsyncSession]`

在 `lifespan` 退出阶段调用 `await app.state.db_engine.dispose()` 释放连接池资源。

## Decisions

### 1. 使用纯 ASGI 中间件实现 `TraceIdMiddleware`
- **选择**：直接实现 ASGI 3.0 callable（`__call__(self, scope, receive, send)`），而非继承 Starlette 的 `BaseHTTPMiddleware`。
- **理由**：`BaseHTTPMiddleware` 会包装响应流并引入额外任务与缓冲开销，在 1.7 实现 SSE 零缓冲流式代理时会导致流式延迟与客户端断连取消异常。纯 ASGI 中间件仅拦截 `http.response.start` 事件追加 `x-maas-trace-id` 响应头，零缓冲且开销极低。
- **备选方案**：使用 `BaseHTTPMiddleware` — 实现略短，但对 SSE 流式有已知缺陷，故排除。

### 2. Trace ID 解析规则与全场景回写保障
- **选择**：
  - 优先解析 `traceparent`：匹配 W3C Trace Context v00 正则 `^00-([0-9a-fA-F]{32})-([0-9a-fA-F]{16})-[0-9a-fA-F]{2}$`，且 `trace_id != "0" * 32` 且 `span_id != "0" * 16`，命中后转为小写 32 位十六进制。
  - 次选解析 `X-Request-Id`：去除首尾空白及可选连字符 `-` 后，若匹配 `^[0-9a-fA-F]{32}$` 且非全零，则转为小写 32 位十六进制。
  - 若均缺失或非法，使用 `uuid.uuid4().hex` 生成 32 位小写十六进制 `trace_id`。
  - 写入 `scope["state"]["trace_id"]`（可通过 `request.state.trace_id` 访问）并绑定 `structlog.contextvars.bind_contextvars(trace_id=trace_id)`；在 `finally` 块中调用 `clear_contextvars()` 防止跨请求污染。
  - 当未捕获异常由最外层处理时，全局 500 异常处理器同步读取 `request.state.trace_id`（若不存在则兜底生成）并写入响应头，确保 500 响应绝不遗漏 `X-Maas-Trace-Id`。
- **备选方案**：直接透传任意字符串作为 `X-Request-Id` — 违反 `AGENTS.md` §5.6 与共享约定 #2 中「统一为 32 位十六进制」的要求，且存在日志注入风险，故排除。

### 3. 统一 OpenAI 错误体系与 `RequestValidationError` 状态码映射
- **选择**：
  - 在 `core/errors.py` 中定义 `MaasError(Exception)` 基类，包含 `http_status: int`、`error_type: str`、`code: str`、`message: str`、`param: str | None = None`、`headers: dict[str, str] | None = None`。
  - 预置通用子类以供后续所有模块复用：`InvalidRequestError (400)`、`AuthenticationError (401)`、`BudgetExceededError (402)`、`PermissionDeniedError (403)`、`NotFoundError (404)`、`RateLimitError (429)`、`InternalServerError (500)`、`UpstreamError (502)`、`UpstreamTimeoutError (504)`。
  - 全局异常处理器统一转换四类异常为 `{"error": {"message": ..., "type": ..., "param": ..., "code": ...}}`：
    1. `MaasError` → 按实例属性返回对应状态码与可选响应头（如 429 的 `Retry-After`）。
    2. `RequestValidationError` → 返回 HTTP `400 Bad Request`，`type="invalid_request_error"`，`code="invalid_request"`，`param` 取首个错误路径字段名（若存在），`message` 为英文可读摘要。
    3. `StarletteHTTPException` → 404 映射 `code="not_found"`，405 映射 `code="method_not_allowed"`，其余 4xx 映射 `invalid_request_error`，5xx 映射 `server_error`。
    4. 未预期 `Exception` → 使用 structlog 记录带 `trace_id` 的结构化错误日志，对外固定返回 HTTP `500` 及通用英文消息 `"Internal server error"`，严禁暴露堆栈或敏感配置。
- **备选方案**：保留 FastAPI 默认 422 校验错误格式 — 与 OpenAI API 契约及 `AGENTS.md` §5.5 不一致，故排除。

### 4. `GET /health` 采用轻量存活探针（Liveness）
- **选择**：`GET /health` 直接返回 `200 OK` 与 `{"status": "ok"}`，不在每次探活时执行数据库查询。
- **理由**：存活探针高频调用且需毫秒级响应；数据库瞬时抖动不应触发容器编排器误杀网关进程。后续若需就绪检查，可扩展独立 `/ready` 端点。
- **备选方案**：在 `/health` 中执行 `SELECT 1` — 增加高频无谓 DB 压力且混淆 liveness 与 readiness，故排除。

### 5. 配置与敏感字段保护
- **选择**：`core/config.py` 中 `Settings(BaseSettings)` 使用 `SettingsConfigDict(env_prefix="MAAS_", env_file=".env", extra="ignore")`，覆盖 `.env.example` 中全部 `MAAS_*` 变量；其中 `admin_master_token` 与 `key_hash_salt` 使用 `pydantic.SecretStr`，防止在日志或对象 repr 中意外泄露明文。

## Database Schema & Alembic Migration Plan

- **业务表变更**：本 Change **不新增任何业务表**。
- **基础设置**：
  - `core/db.py` 定义 `class Base(AsyncAttrs, DeclarativeBase)`，作为所有后续模块 ORM 模型的统一元数据基类。
  - `create_engine_and_sessionmaker(database_url)` 支持 `sqlite+aiosqlite://` 与 `postgresql+asyncpg://`。对于本地文件型 SQLite（非 `:memory:`），启动时自动确保父目录存在（如 `./data/`）。
  - `migrations/env.py` 采用 SQLAlchemy 异步迁移模式（`async_engine_from_config` + `connection.run_sync(do_run_migrations)`），动态从 `Settings().database_url` 读取连接串，并为 SQLite 启用 `render_as_batch=True` 以兼容 `ALTER TABLE`。
- **验证方式**：在测试中可执行 `alembic upgrade head`（空迁移链）及 `Base.metadata` 校验，确认迁移环境可正常运行。

## Hot Path Performance Impact

- **对 `gateway_overhead_ms` 的影响**：
  - `TraceIdMiddleware` 仅执行请求头查找、一次正则校验（或 `uuid4().hex`）、contextvars 绑定及响应头追加，耗时 < 0.05 ms，无任何 IO 与缓冲操作。
  - `GET /health` 无 DB/网络 IO，耗时 < 0.2 ms。
  - 为后续 Phase 1/2/3 模块预留 > 29.5 ms 的 P99 预算空间（目标 < 30 ms）。
- **缓存策略**：本 Change 热路径不访问数据库，无需缓存；`Settings` 在应用启动时加载一次并挂载于 `app.state`。

## Risks / Trade-offs

- **[Risk] FastAPI/Starlette 未捕获异常绕过内层中间件导致 500 响应缺少 `X-Maas-Trace-Id`** → **Mitigation**: 将 `TraceIdMiddleware` 注册为最外层用户中间件，同时在自定义全局 `Exception` 处理器（及 Starlette `ServerErrorMiddleware` 兜底路径）中显式回写 `X-Maas-Trace-Id`，并编写专门的 500 集成测试验证响应头存在。
- **[Risk] 异步并发下 `structlog.contextvars` 跨请求污染** → **Mitigation**: 在 `TraceIdMiddleware` 入口先执行 `clear_contextvars()` 再绑定 `trace_id`，并在 `finally` 块中再次清理，确保单请求隔离。
- **[Risk] 本地开发首次启动 SQLite 时 `./data` 目录不存在导致启动报错** → **Mitigation**: 在 `core/db.py` 解析文件型 SQLite 路径时通过 `Path.parent.mkdir(parents=True, exist_ok=True)` 自动建目录（`:memory:` 跳过）。
- **[Risk] 严格模式 mypy 对 `pydantic-settings` / `structlog` / ASGI 类型标注报错** → **Mitigation**: 全量显式标注 ASGI `Scope`/`Receive`/`Send`（来自 `starlette.types`）与 `Settings` 字段类型，并在最终任务运行 `uv run mypy src` 校验零错误。

## Assumptions

1. `X-Request-Id` 允许传入标准 UUID（含连字符）或 32 位十六进制字符串，统一去除连字符并小写化为 32 位十六进制；其他格式（如 `req-123`）视为非法并回退为新生成 `trace_id`。
2. `RequestValidationError` 统一映射为 HTTP `400 Bad Request`（`code="invalid_request"`），以与 OpenAI API 约定保持一致，而非 FastAPI 默认的 `422`。
3. `GET /health` 为轻量存活探针，不执行外部依赖或数据库连通性检查。
4. `MAAS_ADMIN_MASTER_TOKEN` 与 `MAAS_KEY_HASH_SALT` 在开发/测试环境下允许使用 `.env.example` 默认值，使用 `SecretStr` 封装防止日志泄露。
5. `alembic.ini` 放置于仓库根目录，`migrations/` 目录遵循 `AGENTS.md` §4，为后续 Change 提供异步迁移入口。
