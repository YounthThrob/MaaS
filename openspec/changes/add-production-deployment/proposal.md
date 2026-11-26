# Change: 运维人员可以通过 Docker Compose 一键部署 PostgreSQL + Redis + 网关，从而快速上线生产环境

## Why
当前仓库仅支持本地 SQLite + 内存限流单机运行，缺少生产级容器镜像、PostgreSQL 连接池调优、Docker Compose 编排与一键启停脚本。运维人员需要同时支持「单机 All-in-One（与 vLLM 共置）」与「CPU 控制面（PostgreSQL + Redis + 网关）+ 多 GPU 推理节点」两种拓扑，并通过环境变量平滑切换（PRD §6.2 NFR 部署弹性）。

## What Changes
- 增强 `src/maas_gateway/core/db.py` 与 `src/maas_gateway/core/config.py`，为 PostgreSQL (`asyncpg`) 提供显式连接池参数（`MAAS_DB_POOL_SIZE`、`MAAS_DB_MAX_OVERFLOW`、`MAAS_DB_POOL_PRE_PING`），同时保持 SQLite (`aiosqlite`) 零配置兼容。
- 增强 `GET /health` 端点，支持可选的就绪探针 `GET /health/ready`（检查数据库连接存活与模型注册表就绪，供 Docker/K8s 健康检查使用）。
- 新增生产部署资产：
  - `Dockerfile`（基于 `uv` 多阶段构建、安装 `postgres` + `redis` 生产 extras、非 root 用户运行、内建 `HEALTHCHECK`）与 `.dockerignore`；
  - `docker-compose.yml`（一键拉起 PostgreSQL 16 + Redis 7 + MaaS Gateway，自动执行 `alembic upgrade head` 后启动 `uvicorn`，支持环境变量注入）；
  - `scripts/start.sh`（Linux/macOS）与 `scripts/start.ps1`（Windows）一键启停/迁移脚本，以及更新 `.env.example`。

## Impact
- Affected specs: `api-gateway`
- Affected code:
  - `src/maas_gateway/core/{config,db}.py` & `.env.example`
  - `src/maas_gateway/api/health.py`（或 `main.py` `/health/ready`）
  - `Dockerfile`、`.dockerignore`、`docker-compose.yml`、`scripts/start.sh`、`scripts/start.ps1`（新增）
  - `tests/unit/test_production_deployment.py` & `tests/integration/test_health_readiness_api.py`
