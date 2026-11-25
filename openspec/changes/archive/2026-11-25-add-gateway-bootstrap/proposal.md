# Proposal: 运维人员可以启动网关并通过 `/health` 确认其存活，从而为后续能力提供可运行、可追踪的基础服务

## Why

当前仓库仅包含项目配置与规范文档，尚无任何可运行的网关服务骨架。**运维人员**需要能够启动网关进程并通过 `GET /health` 确认服务存活，**从而**为后续模型注册、虚拟 Key 鉴权、对话代理等全部业务模块提供统一、可运行、可追踪且错误处理一致的基础服务底座。

- **所属阶段**：Phase 1（最小闭环网关 MVP），路线图编号 `1.1`
- **关联 PRD 需求**：`OBS-01`（全局唯一 `trace_id` 生成、透传与 `X-Maas-Trace-Id` 响应头）、`PRD §5.1`（`GET /health` 存活检查）、`AGENTS §5.5`（OpenAI 兼容错误格式与 `MaasError` 体系）
- **前置依赖**：无

## What Changes

- 建立 FastAPI 应用工厂（`create_app()`）与异步 `lifespan` 生命周期管理，支持以 `uvicorn` 启动与优雅关闭。
- 建立横切基础设施（`core/`）：环境变量配置加载（`MAAS_` 前缀）、structlog JSON 结构化日志、可注入 UTC 时钟、SQLAlchemy 2.0 异步数据库 Engine/Session 工厂，以及 Alembic 异步迁移框架初始化。
- 建立全局统一错误处理机制（`MaasError` 异常层级与全局异常处理器），确保所有业务异常、请求校验异常、路由未命中及未预期内部异常均输出 OpenAI 兼容错误格式，且不泄露敏感信息。
- 建立请求追踪中间件：优先沿用合法的 W3C `traceparent` 或 `X-Request-Id`，否则自动生成 32 位十六进制 `trace_id`，绑定至 structlog 上下文，并写入所有响应（含错误响应）的 `X-Maas-Trace-Id` 响应头。
- 新增 `GET /health` 存活检查端点，返回网关运行状态。

## Capabilities

### New Capabilities

- `api-gateway`: 提供网关自身存活检查接口（`GET /health`）以及统一的 OpenAI 兼容错误响应契约（涵盖业务异常、参数校验错误、路由不存在与内部错误）。
- `observability-tracing`: 提供全局唯一 32 位十六进制 `trace_id` 的生成、上游请求头透传（W3C `traceparent` 与 `X-Request-Id`）以及响应头回写（`X-Maas-Trace-Id`）。

### Modified Capabilities

无（当前 `openspec/specs/` 为空，均为首次引入能力）。

## Out of Scope

- 模型注册表配置同步（`config/models.yaml`）与模型 Admin CRUD 接口（分别由 1.2 `add-model-registry-config-sync`、1.3 `add-model-admin-api` 实现）。
- 租户、成本中心、虚拟 Key 签发、吊销、鉴权与限流（分别由 1.4、1.5、1.8 实现）。
- 数据面业务端点 `/v1/models`、`/v1/chat/completions` 及 SSE 流式代理（分别由 1.5、1.6、1.7 实现）。
- 任何业务数据表的新建（本次仅初始化 Alembic 迁移骨架与空基础模型，业务表由各自领域 Change 添加迁移脚本）。
- Trace 落库（`request_traces`）、TTFT/TPOT 采集与 Prometheus `/metrics` 端点（留待 Phase 2 2.8 / 2.9）。
- 遵循 PRD §1.3 全局非目标：不自研推理引擎、不做前端管理画布、不接在线支付、不做模型微调与 GPU K8s 调度。

## Impact

- **对外 API 变更**：
  - 新增 `GET /health`：返回 HTTP `200 OK` 及服务存活状态 JSON（`{"status": "ok"}`）。
  - 全局响应头约定：所有 HTTP 响应（包括 4xx/5xx 错误响应）均包含 `X-Maas-Trace-Id`（32 位小写十六进制字符串）。
  - 全局错误契约：所有错误响应统一返回 `{"error": {"message": "...", "type": "...", "param": null, "code": "..."}}`，符合 OpenAI API 规范。
- **DB Schema 变更**：
  - 无业务数据表变更；仅初始化 `alembic.ini` 与 `migrations/` 异步迁移环境，提供 `Base` 元数据声明与异步会话工厂，支持 SQLite（开发/测试）与 PostgreSQL（生产）双驱动配置。
- **新增第三方依赖**：
  - 无新增依赖。完全复用 `pyproject.toml` 已声明的依赖（`fastapi`、`uvicorn`、`pydantic-settings`、`sqlalchemy[asyncio]`、`alembic`、`aiosqlite`、`structlog`、`httpx` 及开发测试依赖）。
- **受影响代码与配置**：
  - 新建 `src/maas_gateway/main.py`、`src/maas_gateway/core/{config,clock,errors,logging,db}.py`、`src/maas_gateway/api/health.py`、`src/maas_gateway/api/middleware.py`。
  - 新建 `alembic.ini` 与 `migrations/` 目录。
  - 配置项与根目录 `.env.example` 中 `MAAS_*` 变量保持一致。
