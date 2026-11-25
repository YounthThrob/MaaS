# Design: 虚拟 Key RPM/TPM 滑动窗口限流 (`add-key-rate-limiting`)

## Context

动机与范围见 [proposal.md](./proposal.md)。本 Change 位于 Phase 1（路线图 `1.8`），建立在以下前置 Change 的共享约定之上：

- **1.1 (`add-gateway-bootstrap`)**：`main.create_app()` + lifespan、`core/config.py` (`Settings`, `MAAS_` 前缀)、`core/errors.py` (`MaasError` 层级与全局 OpenAI 异常处理器)、`core/clock.py`（可注入 `Clock`）、`core/logging.py`（structlog）。
- **1.4 (`add-virtual-key-issuance`)**：`virtual_keys` 表已包含 `rpm_limit: int | None` 与 `tpm_limit: int | None` 字段。
- **1.5 (`add-virtual-key-model-listing`)**：`api/deps.py` 中的 `authenticate_virtual_key` 返回 `AuthContext(tenant_id, cost_center_id, key_id, allowed_models, max_compliance_level, rpm_limit, tpm_limit)`，且热路径通过进程内 TTL 缓存读取 Key 元数据。
- **1.6 (`add-chat-completions-proxy`) & 1.7 (`add-sse-streaming-proxy`)**：`pipeline/chat.py` 编排 `POST /v1/chat/completions` 的完整生命周期（含非流式与流式分支）。

## Goals / Non-Goals

**Goals:**
- 定义面向 Phase 3 Redis 后端平滑演进的 `RateLimiter` 异步 `Protocol`，先提供零外部依赖的进程内滑动窗口实现。
- 在 `POST /v1/chat/completions` 热路径上实现毫秒级（目标 < 0.2 ms）RPM/TPM 预检与请求后精确 TPM 记账，确保超限请求在调用上游前被拦截。
- 严格遵守 `AGENTS.md` 分层依赖规则与类型安全（`mypy --strict`），支持基于可注入 `Clock` 的确定性单元测试。

**Non-Goals:**
- 不实现 Redis Lua 分布式限流器（Phase 3 `3.6 add-redis-rate-limiter` 通过实现同一 `RateLimiter` Protocol 接入）。
- 不引入第三方 Tokenizer 库（如 `tiktoken`），避免热路径 CPU 阻塞与额外依赖。
- 不暴露 `/metrics` Prometheus 端点（Phase 2 `2.9` 负责）；本 Change 仅输出结构化限流日志并预留可选事件回调接口。

## 代码落位与分层架构

严格遵循 `api → pipeline → modules/*/service → modules/*/repository → core` 分层约束：

| 文件路径 | 职责 |
| :--- | :--- |
| `src/maas_gateway/core/errors.py` | 扩展 `MaasError` 支持可选响应头 `headers: dict[str, str] | None`；新增 `RateLimitExceededError`（`http_status=429`, `error_type="rate_limit_error"`, `code="rate_limit_exceeded"`，自动附带 `Retry-After` 头）；全局异常处理器透传 `exc.headers`。 |
| `src/maas_gateway/core/config.py` | 新增限流配置项：`rate_limit_backend: Literal["memory"] = "memory"`、`rate_limit_window_seconds: int = 60`、`default_rpm_limit: int | None = None`、`default_tpm_limit: int | None = None`（环境变量 `MAAS_*` 同步至 `.env.example`）。 |
| `src/maas_gateway/modules/gateway/rate_limiter.py` | 定义 `RateLimitReservation`、`RateLimitDecision` 数据结构、`RateLimiter` `Protocol`、`InMemorySlidingWindowRateLimiter` 实现，以及轻量启发式 Token 估算函数 `estimate_request_tokens()` / `estimate_text_tokens()`。 |
| `src/maas_gateway/modules/gateway/service.py` | `GatewayService` 持有 `RateLimiter` 实例，对外暴露 `check_and_reserve_rate_limit(...)`、`record_token_usage(...)`、`release_token_reservation(...)`，作为 `pipeline` 访问限流能力的唯一模块入口。 |
| `src/maas_gateway/pipeline/chat.py` | 在鉴权完成后、调用上游前调用 `GatewayService` 执行 RPM/TPM 预检；非流式响应返回后或流式生成器 `finally` 块中按实际 `usage.total_tokens`（或缺失时的估算值）调用记账接口；上游异常时释放 TPM 预占。 |
| `src/maas_gateway/main.py` | 在 `lifespan` 中根据 `Settings` 组装 `InMemorySlidingWindowRateLimiter(clock=clock, window_seconds=...)` 并注入 `GatewayService`。 |

> **分层检查**：`core/errors.py` 与 `core/config.py` 不 import 任何 `modules/`；`pipeline/chat.py` 仅通过 `GatewayService` 公开方法交互，不直接访问 `rate_limiter.py` 内部状态。

## Decisions

### 1. 滑动窗口算法选择：精确滑动窗口日志（Sliding Window Log）

- **决策**：进程内实现采用基于 `collections.deque` 的**精确滑动窗口日志**。每个 `key_id` 维护两个双端队列：`rpm_entries: deque[float]`（记录请求时间戳）与 `tpm_entries: deque[tuple[float, int, str]]`（记录时间戳、Token 数、预占 `reservation_id`）。
- **理由**：
  - 精确满足 60 秒滑动窗口语义，无固定窗口边界双倍突发（Boundary Burst）问题。
  - 可精确计算 `Retry-After = max(1, math.ceil((earliest_ts + window_seconds) - now))`，避免固定值估算不准。
  - 支持通过 `reservation_id` 在请求结束后精准更新预占 Token 为实际 `usage.total_tokens`，或在失败时回滚预占。
- **备选方案**：
  - *固定窗口计数器*：实现简单但存在窗口边界 2x 突发漏洞，且无法精确更新单次请求预占。
  - *令牌桶（Token Bucket）*：适合平滑突发，但与 PRD GW-04 验收场景「同一分钟内第 11 次请求被拒」的窗口计数预期语义有偏差。

### 2. TPM 两阶段记账（预检预占 → 完工修正）与启发式估算

- **决策**：
  1. **预检与原子预占**：在同一次异步锁临界区内，先清理过期条目，再依次校验 RPM（`len(rpm_entries) + 1 <= effective_rpm`）与 TPM（`current_tokens + estimated_input_tokens <= effective_tpm`）。**仅当两者均通过时**才同时写入 RPM 记录与 TPM 预占记录（返回 `reservation_id`）；若任一超限则不写入任何记录并立即抛出 `RateLimitExceededError`。
  2. **完工修正**：请求成功完成后，通过 `record_token_usage(key_id, reservation_id, actual_total_tokens)` 将预占条目的 Token 值替换为上游返回的 `usage.total_tokens`；若上游响应缺失 `usage`（例如旧版引擎或流式中途客户端断连），则使用 `estimated_input_tokens + estimate_text_tokens(accumulated_output_text)` 作为记账值。
  3. **上游失败回滚**：若上游返回 5xx/连接错误/超时，调用 `release_token_reservation(key_id, reservation_id)` 将 TPM 预占置为 0（移除该 TPM 预占条目），但**保留 RPM 计数**，防止异常请求无限穿透重试打垮上游。
  4. **启发式估算公式**：纯内存 O(N) 字符遍历估算：ASCII 字符按 `0.25 token/char`、非 ASCII 字符（如中文）按 `0.75 token/char` 累加后向上取整（至少为 `1`），覆盖 `messages` 文本及序列化后的 `tools` 定义。
- **理由**：无需引入 `tiktoken` 或阻塞线程，微秒级完成；预占机制防止高并发下多个请求同时通过 TPM 预检造成大幅超发；完工修正确保最终窗口计数与真实 `usage` 一致。
- **备选方案**：
  - *仅在请求后记账、请求前只查已消耗*：高并发下易出现瞬间多倍超发，且无法拦截单次超大 Prompt 请求（超过整个 `tpm_limit`）。
  - *预检计入 `max_tokens`*：许多 OpenAI 客户端不传 `max_tokens` 或传极大默认值（如 4096），会导致大量正常短回复请求被误拦截。因此预检仅按估算输入 Token 预占，完工按实际 `total_tokens` 修正。

### 3. 限流在管道中的执行顺序

- **决策**：`POST /v1/chat/completions` 的执行顺序为：
  `Trace 中间件 → authenticate_virtual_key (401) → 模型解析与授权 (404/403) → RPM/TPM 限流预检 (429) → Adapter → 上游调用 → TPM 实际用量记账`。
- **理由**：
  - 鉴权失败（401）优先于限流，避免无效 Key 污染限流状态。
  - 模型不存在（404）或越权（403）属于非法请求，不消耗合法配额，且与 PRD GW-03/GW-04 预期一致。
  - 若请求因限流被拒，通过 structlog 记录 `rate_limit_exceeded` 事件（绑定 `trace_id`、`tenant_id`、`key_id`、`limit_type`、`limit`、`retry_after`，严禁打印明文 Key）。

### 4. 并发安全、时间注入与内存回收

- **决策**：
  - `InMemorySlidingWindowRateLimiter` 内部使用 `asyncio.Lock` 保护窗口状态更新（临界区仅做内存 deque 弹出/追加，耗时微秒级，无任何 await IO）。
  - 依赖 `core/clock.py` 的可注入 `Clock` 获取当前时间戳（`now_timestamp() -> float`），单元测试可通过 `FakeClock` 精确推进 60 秒而无需 `sleep`。
  - 每次访问某 `key_id` 时惰性清理过期条目；当总活跃 Key 桶数量超过阈值（如 10,000）时触发一次惰性全量空桶淘汰，防止长期运行内存无限增长。

### 5. 关键设计假设

1. **限流作用端点**：本 Change 仅对 `POST /v1/chat/completions` 施加 RPM/TPM 限流；`GET /v1/models`、`GET /health` 及 `/admin/v1/*` 不纳入推理限流。
2. **未配置上限行为**：若虚拟 Key 的 `rpm_limit` 或 `tpm_limit` 为 `None`，回退至 `Settings.default_rpm_limit` / `Settings.default_tpm_limit`（默认均为 `None`，表示该维度不限流）。
3. **无新增 Admin API**：管理员通过 `1.4` 已提供的 `POST /admin/v1/keys` 配置 `rpm_limit` / `tpm_limit`，本 Change 不新增 Key 修改端点。
4. **流式兼容**：当 `1.7` 流式分支启用时，在流式包装器的 `finally` 块中完成 TPM 实际/估算记账，确保正常结束或客户端中途断连均正确落账。
5. **指标记录**：Phase 1 尚未暴露 `/metrics`（属 `2.9`），本 Change 通过 structlog 结构化日志记录限流事件，并在 `RateLimiter` 层保留计数回调钩子以便 `2.9` 无缝对接 Prometheus Counter。

## 数据库 Schema 与 Alembic 迁移

- **无 Schema 变更**：复用 `1.4 add-virtual-key-issuance` 已在 `virtual_keys` 表中定义的 `rpm_limit`（`Integer, nullable=True`）与 `tpm_limit`（`Integer, nullable=True`）字段。
- **无需 Alembic 迁移脚本**。

## 热路径性能影响（`gateway_overhead_ms`）

- **零 DB / 零网络 IO**：`rpm_limit` 与 `tpm_limit` 直接来自 `1.5` 进程内 TTL 缓存生成的 `AuthContext`；滑动窗口状态全在内存中操作。
- **时间复杂度**：每次检查摊还复杂度为 $O(1)$（每条记录至多入队一次、过期出队一次），输入 Token 启发式估算对 8KB 文本耗时 < 0.1 ms。
- **预计附加延迟**：P99 < 0.2 ms，远低于 `gateway_overhead_ms` P99 < 30 ms 的总预算。

## Risks / Trade-offs

- **[多 Worker/多实例计数不共享]** 单机多 uvicorn worker 或多容器部署时，进程内滑动窗口各自独立，实际放行速率可能达到 `N × limit` → Phase 1 目标为单进程 MVP；`RateLimiter` Protocol 已隔离存储实现，Phase 3 `3.6 add-redis-rate-limiter` 将通过 Redis Lua 原子脚本无缝替换。
- **[单次请求实际输出远超预估]** 预检仅估算输入 Token，若模型生成超长输出，可能导致当前窗口瞬时略超 `tpm_limit` → 完工后立即按实际 `usage.total_tokens` 记账，窗口内后续请求将被立即拦截，单次误差有界且避免误杀未传 `max_tokens` 的正常请求。
- **[进程重启丢失窗口计数]** 进程内限流状态不持久化，重启后 60 秒窗口清零 → 可接受的 Phase 1 权衡，窗口仅 60 秒，生产高可用场景由 Phase 3 Redis 后端解决。
- **[超高 RPM 下的内存占用]** 单个 Key 若配置极高 `rpm_limit`（如 100,000），deque 节点会占用数 MB 内存 → 配合单 Key 窗口长度 60s 的自然上限与空桶淘汰策略，在 Phase 1 规模下完全可控；高并发生产场景交由 Redis 后端处理。
