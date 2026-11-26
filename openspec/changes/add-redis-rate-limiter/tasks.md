## 1. Redis 基础设施与分布式限流实现（GW-04）
- [ ] 1.1 新建 `src/maas_gateway/core/redis.py`，实现异步 Redis 客户端工厂与关闭逻辑。
- [ ] 1.2 更新 `src/maas_gateway/core/config.py` 与 `.env.example`，将 `MAAS_RATE_LIMIT_BACKEND` 扩展为 `memory | redis | auto`（默认 `auto`）。
- [ ] 1.3 在 `src/maas_gateway/modules/gateway/rate_limiter.py` 实现 `RedisSlidingWindowRateLimiter`（原子 Lua 脚本实现 RPM/TPM 滑动窗口限流与 `Retry-After` 计算）。
- [ ] 1.4 更新 `src/maas_gateway/main.py` lifespan，按配置装配 Redis 或内存限流器并在停机时优雅关闭 Redis 连接。

## 2. 测试与验证
- [ ] 2.1 新增单元测试 `tests/unit/test_redis_rate_limiter.py`（验证多实例共享 RPM/TPM 窗口、时间窗口滑动释放、精确 `Retry-After` 与 `auto`/`redis` 模式配置校验）。
- [ ] 2.2 新增集成测试 `tests/integration/test_redis_rate_limiting_api.py`（验证端到端请求通过 Redis 限流返回 `429` + `Retry-After`）。
- [ ] 2.3 运行 `ruff check`、`ruff format --check`、`mypy src` 与全量 `pytest`，确保全部通过且覆盖率达标。
