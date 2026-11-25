# Design: add-model-health-check

## Context

本设计实现路线图 **1.11 `add-model-health-check`**（动机与范围见 [proposal.md](./proposal.md)，外部行为契约见 [specs/model-registry/spec.md](./specs/model-registry/spec.md)）。

本 Change 建立在以下前置 Change 与 `openspec/roadmap.md`「Phase 1 跨 Change 共享设计约定」之上：
- `1.1 add-gateway-bootstrap`：`main.create_app()` + `lifespan`、`core/config.py`（`Settings`，`MAAS_` 前缀）、`core/errors.py`（`MaasError`）、`core/logging.py`（structlog）、`core/clock.py`（可注入 UTC 时钟）、`core/db.py`（异步 session 工厂）。
- `1.2 add-model-registry-config-sync`：`model_registry` 表（含 `health_status` 与 `updated_at`）、`RegistryService` 进程内只读快照（`get_model()` / `list_models()` / `refresh_snapshot()`）以及 `core/security.resolve_secret_ref()`。
- `1.3 add-model-admin-api`：`api/deps.py` 中的 `require_admin`、`/admin/v1/models` 控制面路由、`RegistryService._write_lock` 写串行化与快照原子替换机制。

## Goals / Non-Goals

**Goals:**
- 在网关 `lifespan` 中以全异步、非阻塞方式运行后台周期健康检查任务，并在停机时优雅取消退出。
- 通过可插拔的探测接口（`Protocol`）与独立状态机，实现连续失败熔断（`active → degraded`）与恢复探测切回（`degraded → active`），并在状态变化时原子持久化与刷新 `RegistryService` 内存快照。
- 严格保护管理员人工决策：跳过 `disabled` 模型周期探测，防止探测与 `PATCH`/`DELETE` 并发时覆盖人工状态。
- 复用控制面 `require_admin` 与 OpenAI 错误格式，提供 `POST /admin/v1/models/{model_id}/healthcheck` 手动即时探测端点。
- 保持数据面热路径零额外开销（`gateway_overhead_ms` 增量 ≈ 0 ms）。

**Non-Goals:**
- 不在数据库中持久化每次探测的历史记录或连续失败计数（避免高频写入放大 SQLite/PostgreSQL 负载）。
- 不实现多实例间基于 Redis 的选主或快照广播（Phase 3 生产化范围）。
- 不实现 Phase 2 Router 选型/Fallback 逻辑与 Prometheus 指标暴露（分别归属 `2.1`–`2.3` 与 `2.9`）。

## Architecture & Code Placement

严格遵守 `AGENTS.md` §4 分层依赖规则（`api → modules/registry/service → modules/registry/repository → core`，`core` 反向零依赖）：

| 文件路径 | 职责说明 |
| :--- | :--- |
| `src/maas_gateway/core/config.py` | 在 `Settings` 中新增健康检查配置：`healthcheck_enabled: bool = True`、`healthcheck_interval_seconds: float = 30.0`、`healthcheck_timeout_seconds: float = 5.0`、`healthcheck_failure_threshold: int = 3`、`healthcheck_recovery_threshold: int = 1`、`healthcheck_concurrency: int = 10`（均带 `MAAS_` 前缀及范围校验）。 |
| `.env.example` | 同步新增 `MAAS_HEALTHCHECK_*` 环境变量示例与说明注释。 |
| `src/maas_gateway/modules/registry/schemas.py` | 新增 `ModelHealthCheckResult`（`model_id`、`healthy`、`health_status`、`previous_status`、`latency_ms`、`checked_at`、`error: str \| None`）。 |
| `src/maas_gateway/modules/registry/health.py` | 新增健康探测与状态机核心：<br>• `UpstreamProber(Protocol)` 与默认实现 `HttpUpstreamProber`（基于共享 `httpx.AsyncClient` 执行探测与耗时测量，脱敏错误信息）<br>• `ModelHealthTracker`（维护各 `model_id` 的连续失败/成功计数与状态转移判定）<br>• `ModelHealthChecker`（提供 `check_model(model_id)`、`run_once()`、`start()`、`stop()`，使用 `asyncio.Semaphore` 限并发）。 |
| `src/maas_gateway/modules/registry/repository.py` | 新增 `update_health_status_if_eligible(session, model_id, new_status, updated_at) -> bool`：在数据库层以 `WHERE model_id = :id AND health_status != 'disabled'` 条件更新状态，返回是否命中更新。 |
| `src/maas_gateway/modules/registry/service.py` | 新增 `apply_health_status(model_id, new_status) -> HealthStatus \| None`：在 `_write_lock` 内调用条件更新、提交事务并刷新只读快照；若模型不存在或已被设为 `disabled`，不写入并返回当前状态/`None`。 |
| `src/maas_gateway/api/deps.py` | 新增 `get_health_checker(request: Request) -> ModelHealthChecker` 依赖，从 `app.state.health_checker` 获取实例。 |
| `src/maas_gateway/api/admin/models.py` | 新增 `POST /{model_id}/healthcheck` 路由（继承 `admin_router` 的 `require_admin` 鉴权），仅做参数与响应组装，业务逻辑全部委托 `ModelHealthChecker.check_model(model_id)`。 |
| `src/maas_gateway/main.py` | 在 `lifespan` 中复用（或初始化）共享 `httpx.AsyncClient`，创建 `ModelHealthChecker` 挂载至 `app.state.health_checker`；当 `settings.healthcheck_enabled` 为真时启动后台周期任务，停机时调用 `await health_checker.stop()` 优雅取消并关闭资源。 |

### 健康检查状态机与并发控制

```mermaid
stateDiagram-v2
    [*] --> active: 初始注册
    active --> active: 探测成功(failures=0) / 失败次数 < failure_threshold
    active --> degraded: 连续失败 >= failure_threshold (写库 + 刷新快照)
    degraded --> degraded: 探测失败(successes=0) / 成功次数 < recovery_threshold
    degraded --> active: 连续成功 >= recovery_threshold (写库 + 刷新快照)
    disabled --> disabled: 后台周期探测跳过; 手动探测仅返回结果不改状态
```

## Decisions

### 决策 1：上游探测路径策略（优先 `{api_base}/models`，404 回退根 `/health`）
- **选择**：默认先对 `{api_base.rstrip("/")}/models` 发起 `GET` 请求；若上游返回 HTTP `404` 且 `api_base` 以 `/v1` 结尾（部分推理网关或引擎仅暴露根路径 `/health`），则自动回退探测 `{api_base 去除末尾 /v1}/health`。任一探测返回 HTTP `2xx` 即判定健康；超时、`httpx.RequestError`、非 `2xx`（如 `500`/`502`/`503`/`401`）或 `resolve_secret_ref()` 缺失环境变量均判定失败。
- **备选**：
  1. 仅固定探测 `/health`：外部云厂商（如 OpenAI / DeepSeek）通常仅暴露 `/v1/models` 而无 `/health`。
  2. 为每个模型在 `model_registry` 新增 `health_check_url` 数据库列：需改动 1.2 表结构并增加 Alembic 迁移与运维配置负担。
- **理由**：无需变更 Schema 即可同时兼容本地 vLLM/SGLang（`/v1/models` 与 `/health` 均支持）与外部 OpenAI 兼容云 API（支持 `/v1/models`），且契合 PRD REG-05「探测 `/v1/models` 或 `/health`」的要求。

### 决策 2：连续失败/成功计数器仅存进程内存，不新增数据库列
- **选择**：`ModelHealthTracker` 在进程内存中按 `model_id` 维护 `consecutive_failures` 与 `consecutive_successes`；仅当判定需要发生状态跳变（`active → degraded` 或 `degraded → active`）时，才写库更新 `model_registry.health_status` 并刷新快照。
- **备选**：在 `model_registry` 表增加 `consecutive_failures`、`last_checked_at` 列，每轮探测都写库。
- **理由**：周期探测频率高（默认每 30 秒遍历全部模型），若每次探测都写库，在 SQLite 开发环境下会造成不必要的写锁竞争；状态未变时不写库可使常规周期探测对数据库零写入开销。进程重启后从持久化 `health_status` 继续探测，行为可预测且无需 Alembic 迁移。

### 决策 3：探测并发与人工 `PATCH` / `DELETE` 的竞态保护
- **选择**：在 `RegistryService.apply_health_status()` 中复用 1.3 引入的 `_write_lock`，并在 repository 层执行条件更新 `UPDATE model_registry SET health_status = :new, updated_at = :now WHERE model_id = :id AND health_status != 'disabled'`。若更新行数为 0（说明模型已被删除或已被管理员改为 `disabled`），则放弃状态变更并清理内存计数器；若管理员通过 `PATCH` 手动将模型切回 `active` 或 `disabled`，在下一轮探测读取最新快照状态时检测到状态与追踪器基线不一致，自动重置该模型的连续计数。
- **备选**：直接根据探测开始前读取的模型状态无条件覆盖写库。
- **理由**：上游探测可能持续数秒（直至超时），期间管理员可能已执行紧急摘流（`disabled`）或删除模型；条件写库保证健康检查永远不会覆盖人工 `disabled` 决策，也不会触发对已删除记录的异常写入。

### 决策 4：后台任务生命周期与共享 `httpx.AsyncClient`
- **选择**：健康检查复用 `lifespan` 中创建的全局 `httpx.AsyncClient`（每次探测请求显式传入 `timeout=httpx.Timeout(settings.healthcheck_timeout_seconds)`），不每轮重建连接池；后台循环通过 `asyncio.create_task()` 启动，使用 `asyncio.Event` 或 `task.cancel()` 在 `lifespan` shutdown 阶段立即中断休眠并等待退出；单轮探测内使用 `asyncio.Semaphore(settings.healthcheck_concurrency)` 与 `asyncio.gather(..., return_exceptions=True)` 并发执行，隔离单模型异常。
- **备选**：引入 APScheduler / Celery 等外部调度库，或串行逐个探测。
- **理由**：遵守 AGENTS.md §3 不引入多余依赖与 §5.2 复用 `httpx.AsyncClient` 约束；并发探测避免单个超时节点拖慢整轮探测周期；测试环境中可通过 `MAAS_HEALTHCHECK_ENABLED=false` 关闭后台循环，直接调用 `run_once()` 或 `check_model()` 实现确定性单测与集成测试。

### 决策 5：控制面手动探测 `POST /admin/v1/models/{model_id}/healthcheck` 的状态联动
- **选择**：手动探测复用 `ModelHealthChecker.check_model(model_id)`：
  - 若模型为 `active` 或 `degraded`，本次探测结果计入连续失败/成功计数，达到阈值时立即触发状态切换（写库 + 刷新快照），并返回切换前后的 `previous_status` 与 `health_status`。
  - 若模型为 `disabled`，仍执行上游探测以帮助运维在重新上线前验证上游可用性，但**不修改** `disabled` 状态，也不累积自动恢复计数。
  - 错误信息 `error` 仅返回脱敏后的简短类别与原因（如 `"timeout"`、`"http_503"`、`"connection_error"`、`"missing_secret_ref:DEEPSEEK_API_KEY"`），严禁包含请求头或密钥明文。
- **备选**：手动探测纯只读、永不更新状态。
- **理由**：运维排查完上游故障后调用手动探测，若上游已恢复且满足恢复阈值，立即可见模型恢复为 `active`，无需干等下一个周期；同时保留 `disabled` 保护，兼顾安全性与运维效率。

## Database Schema & Migration Plan

- **Schema 变更**：**无**。直接复用 `1.2` 建立的 `model_registry` 表，无需新增 Alembic 迁移脚本。
- **复用字段与索引**：
  - `model_id` (`String(128)`, `PK`)：用于单模型定位与条件更新。
  - `health_status` (`String(16)`, `INDEX`)：合法值 `active` / `degraded` / `disabled`，由本 Change 的状态机在 `active` ↔ `degraded` 间自动流转。
  - `updated_at` (`DateTime(timezone=True)`)：状态变化时通过 `core/clock.py` 注入的 UTC 时钟更新。
- **跨库兼容性**：条件 `UPDATE ... WHERE model_id = :id AND health_status != 'disabled'` 为标准 SQL，完全兼容 SQLite (`aiosqlite`) 与 PostgreSQL (`asyncpg`)。

## Hot-Path Performance Impact

- **对 `gateway_overhead_ms` 的影响**：**零增量（≈ 0 ms）**。所有上游探测均在后台异步协程或低频控制面请求中执行，完全不进入数据面请求热路径。
- **缓存与快照刷新策略**：数据面继续通过 `RegistryService.get_model()` / `list_models()` 无锁读取进程内只读快照；后台探测仅在 `health_status` 真正发生跳变时（低频事件）才获取 `_write_lock` 写库并原子替换快照引用，对热路径吞吐与延迟无任何干扰。

## Risks / Trade-offs

- **[重启后连续失败计数归零]** → 进程内存中计数在网关重启后会重置为 0，处于临界失败（如已失败 2 次）的模型需重新累计至阈值。这是避免高频写库的合理权衡，且已熔断为 `degraded` 的模型状态已持久化在 DB 中，重启后仍保持 `degraded` 直至恢复探测通过。
- **[上游短时抖动引发频繁状态震荡（Flapping）]** → 默认失败阈值为 `3` 次可有效过滤单次网络毛刺；恢复阈值默认 `1` 次满足 PRD 验收场景「直至恢复探测通过」，生产环境可通过 `MAAS_HEALTHCHECK_RECOVERY_THRESHOLD=2` 或更高值抑制抖动。
- **[探测请求自身产生上游认证错误或速率消耗]** → 周期默认 `30s`、轻量 `GET /models` 或 `/health` 不消耗推理算力与 Token；当 `api_key_ref` 缺失时在本地立即失败并返回脱敏错误，不发送无效网络请求。
- **[多实例部署下各实例独立探测（Phase 1 限制）]** → Phase 1 为单实例 MVP；Phase 3 多实例部署时可引入 Redis 分布式锁或仅由 Leader 探测并通过 Pub-Sub 广播刷新快照，无需修改本 Change 的对外 API 与状态机契约。

## Assumptions

1. **依赖 1.1 / 1.2 / 1.3 已就绪**：`RegistryService` 已挂载在 `app.state.registry_service` 且提供只读快照与 `_write_lock` 串行刷新机制；`require_admin` 与 `/admin/v1/models` 路由已在 `api/admin/models.py` 建立；`resolve_secret_ref()` 已在 `core/security.py` 提供。
2. **默认阈值约定**：`MAAS_HEALTHCHECK_FAILURE_THRESHOLD` 默认 `3`（对齐 PRD REG-05 验收场景），`MAAS_HEALTHCHECK_RECOVERY_THRESHOLD` 默认 `1`（对齐 PRD 场景「直至恢复探测通过」），均支持环境变量覆写。
3. **探测路径回退约定**：优先探测 `{api_base}/models`；仅当返回 `404` 且 `api_base` 以 `/v1` 结尾时回退探测 `{root}/health`，无需为模型表新增列。
4. **测试环境可关闭后台循环**：默认 `MAAS_HEALTHCHECK_ENABLED=true`，集成测试可通过配置 `MAAS_HEALTHCHECK_ENABLED=false` 避免不可控定时任务干扰，并显式驱动 `run_once()` 或调用 `POST /admin/v1/models/{model_id}/healthcheck`。
5. **共享 `httpx.AsyncClient`**：若前置或并行 Change（如 1.6）已在 `lifespan` 中创建 `app.state.http_client`，本 Change 直接复用；否则在 `lifespan` 中统一创建并在停机时 `aclose()`。
