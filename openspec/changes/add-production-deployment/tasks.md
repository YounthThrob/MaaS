## 1. PostgreSQL 连接池与就绪探针（NFR 部署弹性）
- [ ] 1.1 在 `src/maas_gateway/core/config.py` 与 `.env.example` 新增 `MAAS_DB_POOL_SIZE`、`MAAS_DB_MAX_OVERFLOW` 与 `MAAS_DB_POOL_PRE_PING`。
- [ ] 1.2 更新 `src/maas_gateway/core/db.py`，按方言安全应用 PostgreSQL 连接池参数，保持 SQLite 兼容。
- [ ] 1.3 新增 `GET /health/ready` 就绪探针（检查 DB `SELECT 1`，正常 `200`，异常 `503`）。

## 2. 容器化与一键部署脚本
- [ ] 2.1 新增多阶段 `Dockerfile`（`uv` + `postgres`/`redis` extras + 非 root 用户 + `HEALTHCHECK`）与 `.dockerignore`。
- [ ] 2.2 新增 `docker-compose.yml`（PostgreSQL 16 + Redis 7 + MaaS Gateway + 健康检查 + 环境变量注入）。
- [ ] 2.3 新增 `scripts/start.sh` 与 `scripts/start.ps1` 一键迁移并启动脚本。

## 3. 测试与验证
- [ ] 3.1 新增单元测试 `tests/unit/test_production_deployment.py`（验证 PostgreSQL vs SQLite 引擎参数构建、`docker-compose.yml` 结构与无硬编码密钥、`Dockerfile` 非 root 与健康检查）。
- [ ] 3.2 新增集成测试 `tests/integration/test_health_readiness_api.py`（验证 `/health/ready` 正常 `200` 与 DB 异常 `503`）。
- [ ] 3.3 运行 `ruff check`、`ruff format --check`、`mypy src` 与全量 `pytest`，确保全部通过且覆盖率达标。
