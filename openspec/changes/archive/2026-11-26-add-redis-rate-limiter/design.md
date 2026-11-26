## Context
PRD `GW-04` 与 `AGENTS.md §3` 规定生产限流使用 Redis（Lua 原子脚本），开发环境可降级进程内实现。`pyproject.toml` 已声明可选依赖 `redis = ["redis>=5.0"]` 与开发依赖 `fakeredis>=2.23`。

## Goals / Non-Goals
- **Goals**：
  - 使用 Redis Sorted Set (`ZSET`) + Lua 原子脚本实现分布式滑动窗口 RPM 与 TPM 限流：
    - `maas:rl:rpm:{key_id}`：member 为 `<now_ms>:<unique_seq>`，score 为 `now_ms`，Lua 原子执行 `ZREMRANGEBYSCORE` → `ZCARD` → 若 `< limit` 则 `ZADD` + `PEXPIRE`，否则返回最早记录时间以计算 `retry_after_seconds`。
    - `maas:rl:tpm:{key_id}`：member 为 `<now_ms>:<unique_seq>:<tokens>`，score 为 `now_ms`，Lua 原子清理窗口外记录并累加窗口内 token 总和；支持预检查与请求结束后 `record_tokens()` 补记实际消耗。
  - 多网关实例共享同一 Redis 时，跨实例请求严格共享同一个 RPM/TPM 配额。
  - 当 `rate_limit_backend="auto"` 且 `MAAS_REDIS_URL` 为空时自动降级 `InMemorySlidingWindowRateLimiter`；当 `rate_limit_backend="redis"` 但 `MAAS_REDIS_URL` 为空时启动快速报错（fail-fast）。
- **Non-Goals**：
  - 不强依赖真实 Redis 服务运行单元测试；测试使用 `fakeredis.aioredis`（若环境缺少 `lupa` Lua 引擎，测试中同时验证脚本逻辑与 Redis 事务/mock 路径，并在设计中考虑 `redis.asyncio` 兼容）。

## Decisions
1. **依赖处理**：
   - 将 `redis>=5.0` 加入可选或核心依赖（若运行 `uv sync --extra redis` 可用，且在 `core/redis.py` 中对未安装 `redis` 时给出清晰提示；为保证开发测试零额外步骤，可将其列入 `pyproject.toml` dev/optional 并在 `core/redis.py` 中延迟 import 或直接配合 `redis.asyncio`）。
2. **Lua 脚本与降级策略**：
   - 生产执行 `EVAL` Lua 原子脚本保证并发无竞态；所有 key 设置 `PEXPIRE(window_ms + 1000)` 防止内存泄漏。
3. **时钟注入**：
   - `RedisSlidingWindowRateLimiter` 接收 `Clock`，将当前毫秒时间戳 `now_ms` 作为 `ARGV` 传入 Lua，便于单元测试精确模拟时间推进。
