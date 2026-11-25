# Design

## Context

本变更（路线图 1.5 `add-virtual-key-model-listing`）的业务动机与范围见 [proposal.md](./proposal.md)。技术背景与前置依赖如下：

- **1.1 应用骨架**：已建立 `create_app()` + lifespan、`core/config.py`（`MAAS_` 前缀）、`core/errors.py`（`MaasError` 层级与 OpenAI 错误处理器）、`core/logging.py`（structlog + `trace_id` 中间件 + `X-Maas-Trace-Id` 响应头）、`core/clock.py`（可注入 UTC 时钟）、`core/db.py`（异步会话工厂）。
- **1.2 模型注册表**：已建立 `model_registry` 表与 `RegistryService`，并维护进程内只读快照（`get_model` / `list_models`），写操作后刷新快照，热路径不查库。
- **1.4 租户与虚拟 Key**：已建立 `tenants` / `cost_centers` / `virtual_keys` 表、`core/security.py`（Key 生成、加盐 SHA-256 哈希、前缀脱敏、常量时间比对）及 `GatewayService`（签发、吊销、按哈希查 Key）。
- **共享设计约定（`openspec/roadmap.md` #6）**：数据面鉴权依赖 `authenticate_virtual_key` 位于 `api/deps.py`，返回 `AuthContext(tenant_id, cost_center_id, key_id, allowed_models, max_compliance_level, rpm_limit, tpm_limit)`，后续 1.6 对话代理与 1.8 限流将直接复用。

## Goals / Non-Goals

**Goals:**
- 提供可复用的数据面虚拟 Key 认证依赖 `authenticate_virtual_key` 与不可变 `AuthContext`，满足 1.5 及后续所有 `/v1/*` 端点复用需求。
- 在热路径上实现全内存认证与模型过滤（缓存命中零 DB IO），确保 `gateway_overhead_ms` 增量 < 1 ms。
- 保证虚拟 Key 吊销与过期在单实例内即时生效，且日志与错误响应绝不泄露明文 Key。
- 实现严格遵守分层依赖的 `GET /v1/models` OpenAI 兼容端点，隔离上游内部配置字段。

**Non-Goals:**
- 不引入 Redis 分布式认证缓存或跨实例失效广播（留待 Phase 3）。
- 不在 `model-registry` 模块内引入对 `api-gateway` 模块的直接依赖。
- 不实现对话转发、模型越权 `403` 校验（属 1.6）或限流 `429`（属 1.8）。

## Code Placement & Architecture

严格遵循 AGENTS.md 分层规则：`api → pipeline → modules/*/service → modules/*/repository → core`，模块间不跨访 repository/ORM：

| 文件路径 | 职责说明 |
| :--- | :--- |
| `src/maas_gateway/core/config.py` | 新增 `auth_cache_ttl_seconds: int = 60` 与 `auth_cache_max_size: int = 10000`（环境变量 `MAAS_AUTH_CACHE_TTL_SECONDS` / `MAAS_AUTH_CACHE_MAX_SIZE`），同步更新 `.env.example` |
| `src/maas_gateway/modules/gateway/schemas.py` | 定义不可变 `AuthContext`（`tenant_id`, `cost_center_id`, `key_id`, `allowed_models`, `max_compliance_level`, `rpm_limit`, `tpm_limit`） |
| `src/maas_gateway/modules/gateway/cache.py` | 实现进程内有界 TTL 缓存 `VirtualKeyCache`：主索引 `key_hash -> CachedKeyEntry`，辅助索引 `key_id -> key_hash` 与 `tenant_id -> set[key_hash]`，支持 O(1) 吊销失效与按租户失效 |
| `src/maas_gateway/modules/gateway/repository.py` | 补充/确认按 `key_hash` 联查 `virtual_keys` 与 `tenants.status` 的只读查询方法（复用 1.4 表结构） |
| `src/maas_gateway/modules/gateway/service.py` | 新增 `authenticate_key(raw_key: str) -> AuthContext`：前缀快速校验 → 加盐哈希 → 查缓存/回源 DB → 常量时间比对 + 状态/过期/租户启用校验 → 写入缓存；在 `revoke_key(key_id)` 成功写库后主动调用 `cache.invalidate_by_key_id(key_id)` |
| `src/maas_gateway/modules/registry/schemas.py` | 新增 OpenAI 列表契约 DTO：`OpenAIModelObject`（`id`, `object="model"`, `created`, `owned_by`）与 `OpenAIModelListResponse`（`object="list"`, `data`） |
| `src/maas_gateway/modules/registry/service.py` | 新增 `list_accessible_models(allowed_models: Sequence[str], max_compliance_level: str) -> list[ModelRecord]`：基于进程内只读快照 `list_models()` 过滤 `health_status == "active"`、白名单与合规等级，并按 `model_id` 升序返回 |
| `src/maas_gateway/api/deps.py` | 新增 FastAPI 依赖 `authenticate_virtual_key`：提取 `Authorization: Bearer <token>`，调用 `GatewayService.authenticate_key()`，鉴权成功后通过 `structlog.contextvars.bind_contextvars(tenant_id=..., key_id=...)` 绑定日志上下文，失败统一抛出 `MaasError(http_status=401, type="authentication_error", code="invalid_api_key")` |
| `src/maas_gateway/api/v1/models.py` | 新增 `GET /v1/models` 路由：仅做依赖注入（`AuthContext`、`RegistryService`）与 DTO 组装，不写业务逻辑 |
| `src/maas_gateway/main.py` | 在 lifespan 中初始化 `VirtualKeyCache` 并注入 `GatewayService`，注册 `api/v1/models.py` 路由至 `/v1` |

## Decisions

### 1. 进程内有界 TTL 缓存与吊销即时失效

- **决策**：在 `modules/gateway/cache.py` 使用标准库 `collections.OrderedDict` 实现有界 LRU+TTL 缓存 `VirtualKeyCache`，通过注入的 `Clock` 判断条目 TTL；同时维护 `key_id -> key_hash` 反向索引，使 `GatewayService.revoke_key(key_id)` 能在 O(1) 内即时清除对应缓存条目。缓存中仅保存脱敏后的 `AuthContext` 与 `expires_at`（不存明文 Key），且不缓存鉴权失败结果。
- **理由**：零新增第三方依赖；完全兼容可注入 `Clock` 便于确定性单元测试；不缓存负结果避免恶意随机 Key 扫描驱逐合法热点 Key。
- **备选方案**：
  - 每次请求直接查 DB：增加 2–5 ms 数据库往返，违背 AGENTS.md §5.2「热路径禁止每请求查库」要求。
  - 引入 `cachetools`：需新增第三方依赖，且仍需自行封装 `key_id` 反向索引与可注入时钟。

### 2. 缓存命中时二次校验 `expires_at`

- **决策**：`CachedKeyEntry` 额外保存虚拟 Key 的 `expires_at`；每次缓存命中时仍用 `clock.now()` 校验 `expires_at is None or expires_at > now`，若已过期则立即驱逐该条目并抛出 401。
- **理由**：即使 Key 过期时间落在缓存 TTL 窗口内，也能做到零延迟精确过期拒绝，测试也无需等待 TTL。
- **备选方案**：仅将缓存条目过期时间设为 `min(ttl, expires_at - now)` → 逻辑等价，但显式二次校验更清晰且防御时钟回拨/测试时钟快进。

### 3. 模型可见性过滤规则与合规等级比较

- **决策**：`RegistryService.list_accessible_models` 对进程内快照执行三项「与」条件过滤：
  1. `model.health_status == "active"`（排除 `disabled` 与 `degraded`）；
  2. `"*" in allowed_models` 或 `model.model_id in allowed_models`；
  3. `COMPLIANCE_RANK[model.compliance_level] <= COMPLIANCE_RANK[max_compliance_level]`（其中 `L1_PUBLIC=1`、`L2_INTERNAL=2`、`L3_CONFIDENTIAL=3`）。
  结果按 `model_id` 字典序升序排列。
- **理由**：同时满足 PRD GW-03（白名单 + 允许访问的最高数据合规等级）与 REG 场景 1 / §5.1（仅返回状态可用的模型）；`degraded` 节点已被熔断，不应作为可用模型呈现给业务方。
- **备选方案**：仅排除 `disabled` 而保留 `degraded` → 会向业务开发者暴露不可用模型，与 PRD §5.1「状态可用」矛盾。

### 4. `api-gateway` 与 `model-registry` 模块解耦

- **决策**：`api/v1/models.py` 路由层分别依赖注入 `AuthContext` 与 `RegistryService`，将 `auth.allowed_models` 和 `auth.max_compliance_level` 作为纯参数传入 `RegistryService.list_accessible_models(...)`，`model-registry` 模块不 import `api-gateway` 任何类或模型。
- **理由**：严格满足 AGENTS.md §4 模块隔离约束，避免未来模块演进产生循环依赖。
- **备选方案**：让 `RegistryService` 直接接收 `AuthContext` → 引入跨模块强依赖。

### 5. 无效 Key 前缀快速拒绝

- **决策**：在计算哈希和查库前，若 `Authorization` 缺失、非 `Bearer <token>` 格式、Token 为空或不以 `sk-maas-` 开头，直接抛出 401 `invalid_api_key`，不触发数据库查询。
- **理由**：低成本拦截格式错误的探测流量，保护数据库与连接池；所有失败分支统一返回相同错误码 `invalid_api_key`，避免向攻击者暴露细粒度失败原因。

## Data Model & Migration Plan

- **Schema 变更**：无新增表、无字段变更、无 Alembic 迁移。
- **复用表与索引**：
  - `virtual_keys`（1.4 建立）：按 `key_hash` 唯一索引查询，读取 `id`, `tenant_id`, `cost_center_id`, `key_hash`, `allowed_models`, `max_compliance_level`, `rpm_limit`, `tpm_limit`, `status`, `expires_at`。
  - `tenants`（1.4 建立）：通过外键 `virtual_keys.tenant_id = tenants.id` 联查 `tenants.status`，验证租户未停用。
  - `model_registry`（1.2 建立）：数据面仅读取 `RegistryService` 进程内只读快照，不访问数据库。
- **回滚策略**：纯应用层变更，回滚代码版本即可，无数据迁移风险。

## Hot-Path Performance & Caching

- **缓存命中路径**（常态）：`Bearer` 头解析 + 加盐 SHA-256 哈希（< 0.05 ms）+ `OrderedDict` O(1) 查找 + `clock.now()` 过期检查 + `RegistryService.list_models()` 内存快照线性过滤（模型数通常 < 100，< 0.1 ms）。整体 `gateway_overhead_ms` 增量 < 1 ms，远低于 30 ms P99 目标。
- **缓存未命中路径**（冷启动/TTL 过期）：单次异步主键/唯一索引联查 `virtual_keys JOIN tenants`，回填缓存。
- **内存边界**：受 `MAAS_AUTH_CACHE_MAX_SIZE`（默认 10000）限制，超限时按 LRU 淘汰最久未访问条目，预计常驻内存 < 10 MB。

## Risks / Trade-offs

- `[多实例部署下吊销缓存短暂延迟]` → Phase 1 为单机 MVP，本实例吊销即时失效；多实例部署时其他实例最多存在 `MAAS_AUTH_CACHE_TTL_SECONDS`（默认 60s）窗口，Phase 3 引入 Redis 共享缓存或失效通知解决。
- `[租户停用后已缓存 Key 在 TTL 内短暂有效]` → `VirtualKeyCache` 预留 `invalidate_by_tenant_id(tenant_id)` 方法，供租户停用逻辑联动调用，同时默认 60s TTL 控制最大暴露窗口。
- `[高并发缓存击穿]` → 单个热点 Key 过期瞬间可能出现少量并发回源查询，因 `key_hash` 有唯一索引且只读查询极快，Phase 1 可接受；若后续高并发压测有瓶颈再加 per-key `asyncio.Lock` 合并回源。

## Assumptions

1. 1.2 的 `RegistryService.list_models()` 已返回进程内只读快照，且模型对象包含 `model_id`、`provider`、`compliance_level`、`health_status`、`created_at` 字段。
2. 1.4 的 `virtual_keys` 表已包含 `max_compliance_level` 字段并对 `key_hash` 建立唯一索引，且 `GatewayService.revoke_key(key_id)` 已实现。
3. `GET /v1/models` 仅返回 `health_status == "active"` 的模型，同时排除 `disabled` 与 `degraded`。
4. 合规等级按 `L1_PUBLIC < L2_INTERNAL < L3_CONFIDENTIAL` 比较，虚拟 Key 仅能看到 `model.compliance_level <= key.max_compliance_level` 的模型。
5. OpenAI 列表项的 `owned_by` 映射为 `model.provider`，`created` 映射为 `model.created_at` 的整型 UTC Unix 秒级时间戳（若缺失则回退为网关启动时间戳）。
