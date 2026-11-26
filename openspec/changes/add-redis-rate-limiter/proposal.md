# Change: 运维人员可以在多实例部署下使用 Redis 共享限流状态，从而保证限流全局准确

## Why
Phase 1（1.8）实现的 `InMemorySlidingWindowRateLimiter` 仅在单进程内生效。在生产环境多副本水平扩展部署下，同一虚拟 Key 的请求会被负载均衡分散到不同网关实例，需要基于 Redis Lua 原子脚本的分布式滑动窗口限流器来保证全局 RPM / TPM 限流准确，同时在本地开发未配置 Redis 时自动平滑降级到内存实现（PRD `GW-04`、AGENTS.md §3）。

## What Changes
- 新增 `src/maas_gateway/core/redis.py`，提供基于 `redis.asyncio` 的异步 Redis 客户端创建与 lifespan 关闭管理（未安装或未配置 `MAAS_REDIS_URL` 时返回 `None`）。
- 在 `src/maas_gateway/modules/gateway/rate_limiter.py` 实现 `RedisSlidingWindowRateLimiter`（遵循既有 `RateLimiter` Protocol），使用 Lua 原子脚本执行 RPM 与 TPM 滑动窗口计数、扣减与过期清理，并计算精确 `Retry-After`。
- 扩展 `Settings.rate_limit_backend` 支持 `"memory" | "redis" | "auto"`（默认 `"auto"`：当 `MAAS_REDIS_URL` 非空时启用 Redis，否则自动降级为内存实现）。
- 在 `main.py` lifespan 中根据配置初始化 Redis 客户端并注入 `RedisSlidingWindowRateLimiter`。

## Impact
- Affected specs: `api-gateway`
- Affected code:
  - `src/maas_gateway/core/redis.py`（新增）
  - `src/maas_gateway/core/config.py` & `.env.example`
  - `src/maas_gateway/modules/gateway/rate_limiter.py`
  - `src/maas_gateway/main.py`
  - `tests/unit/test_redis_rate_limiter.py` & `tests/integration/test_redis_rate_limiting_api.py`
