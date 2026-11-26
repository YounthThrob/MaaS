## Context
PRD §6.2 部署弹性要求支持「单机 All-in-One（SQLite + 内存）」与「生产多实例（PostgreSQL + Redis）」两种拓扑，通过环境变量平滑切换。

## Goals / Non-Goals
- **Goals**：
  - `core/db.py` 自动识别方言：非 SQLite URL（如 `postgresql+asyncpg://...`）应用 `pool_size`、`max_overflow`、`pool_pre_ping=True`；SQLite URL 保持兼容配置（不传无效池参数）。
  - 提供 `GET /health`（轻量存活探针，保持 Phase 1 契约不变）与 `GET /health/ready`（执行 `SELECT 1` 验证 DB 连通性，异常时返回 HTTP `503`）。
  - `Dockerfile` 使用官方 Python 3.10 slim + `uv` 多阶段构建，安装 `--extra postgres --extra redis`，以非 root 用户 `maas` 运行，入口先跑 `alembic upgrade head` 再启动 `uvicorn maas_gateway.main:create_app --factory`。
  - `docker-compose.yml` 定义 `postgres`（带 `pg_isready` healthcheck）、`redis`（带 `redis-cli ping` healthcheck）、`gateway`（依赖两者 healthy，挂载 `./config/models.yaml:ro`，暴露 `8080`）。
  - 严禁在 `Dockerfile` / `docker-compose.yml` 中硬编码真实生产密码或 API Key（使用环境变量占位符 + `.env`）。
- **Non-Goals**：
  - 不在 CI/单元测试中强制运行 `docker build`（Windows/沙箱环境可能无 Docker daemon）；通过单元测试校验 `docker-compose.yml` YAML 结构、`Dockerfile` 关键指令、PostgreSQL engine 参数构建与 `/health/ready` 集成测试。

## Decisions
1. **向后兼容**：
   - `GET /health` 响应体与状态码保持 100% 不变；新增 `GET /health/ready` 返回 `{"status": "ready", "database": "ok"}` 或 `503 {"status": "not_ready", "database": "error"}`。
2. **启动迁移安全**：
   - 仅在显式配置或容器启动脚本中执行 `alembic upgrade head`，应用代码绝不调用 `create_all`（严格遵守 `AGENTS.md §5.6`）。
