# Design

## Context

参见 [proposal.md](./proposal.md) 的背景与动机。本 Change（路线图 1.4）建立在 `1.1 add-gateway-bootstrap` 提供的应用骨架之上（包含 `main.create_app()`、`core/config.py`、`core/errors.py`、`core/logging.py`、`core/clock.py`、`core/db.py`、`migrations/` 以及 `X-Maas-Trace-Id` 中间件）。

根据《Phase 1 跨 Change 共享设计约定》：
- 第 4 条：`api/deps.py` 中的 `require_admin` 负责校验 `Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN>`（使用 `hmac.compare_digest`），失败抛出 401 `MaasError`。
- 第 5 条：本 Change 建立 `tenants` / `cost_centers` / `virtual_keys` 三张表；Key 生成、加盐哈希、前缀脱敏位于 `core/security.py`；`GatewayService` 提供签发、吊销、按哈希查 Key。
- 第 6 条：后续 `1.5 add-virtual-key-model-listing` 将直接调用 `GatewayService` 按哈希查询 Key 并构建数据面 `AuthContext` 与进程内 TTL 缓存。

## Goals / Non-Goals

**Goals:**
- 严格遵循 `AGENTS.md` 分层依赖规则（`api → modules/gateway/service → modules/gateway/repository → core`），实现租户、成本中心与虚拟 Key 的控制面管理与持久化。
- 确保虚拟 Key 明文绝不落库、不进日志、仅在签发响应返回一次，且具备高熵随机性与加盐 SHA-256 防彩虹表能力。
- 在 Repository 层强制多租户归属校验与 `tenant_id` 查询过滤，防止跨租户越权归属或数据泄漏。
- 为 1.5 数据面鉴权预留低开销的按哈希查询接口与吊销事件回调扩展点。

**Non-Goals:**
- 不实现数据面鉴权依赖 `authenticate_virtual_key`、进程内 Key TTL 缓存或 `/v1/*` 数据面路由（留给 1.5 / 1.6）。
- 不实现 RPM/TPM 限流执行逻辑（留给 1.8）或预算扣减与 402 阻断（留给 Phase 2）。
- 不实现租户 `safety_policy` 的配置编辑接口与内容审核规则（留给 Phase 3）。

## 代码落位（遵守 AGENTS.md §4 分层规则）

```text
src/maas_gateway/
├── core/
│   ├── config.py                     # 确认暴露 admin_master_token / key_hash_salt（对应 .env.example）
│   ├── errors.py                     # 复用/补充 AuthenticationError(401)、NotFoundError(404)、ValidationError(400)
│   └── security.py                   # [新增/扩展] generate_virtual_key() / hash_virtual_key() / mask_key_prefix() / verify_secret_token()
├── modules/
│   └── gateway/
│       ├── __init__.py
│       ├── models.py                 # [新增] TenantORM, CostCenterORM, VirtualKeyORM
│       ├── schemas.py                # [新增] Pydantic v2 DTO（创建请求、响应、分页封装、ComplianceLevel/KeyStatus 枚举）
│       ├── repository.py             # [新增] GatewayRepository（仅本模块使用，强制 tenant_id 过滤）
│       └── service.py                # [新增] GatewayService（模块对外唯一入口：租户/成本中心/Key CRUD、吊销、get_key_by_hash）
├── api/
│   ├── deps.py                       # 复用 1.3 的 require_admin（若 1.3 未合入则按共享约定第 4 条提供一致实现）与 get_gateway_service
│   └── admin/
│       ├── __init__.py
│       ├── tenants.py                # [新增] POST/GET /admin/v1/tenants
│       ├── cost_centers.py           # [新增] POST/GET /admin/v1/cost-centers
│       └── keys.py                   # [新增] POST/GET /admin/v1/keys, POST /admin/v1/keys/{key_id}/revoke
└── main.py                           # 注册 admin tenants / cost_centers / keys 路由

migrations/versions/
└── <rev>_add_tenant_cost_center_virtual_key.py  # [新增] Alembic 迁移脚本
```

**分层依赖校验**：
- `api/admin/*` 仅调用 `deps.py` 与 `GatewayService` 公开方法及 `schemas.py`，不直接访问 `repository.py` 或 ORM 模型，不编写业务逻辑。
- `core/security.py` 不 import 任何 `modules/` 或 `api/` 代码。
- `GatewayService` 不暴露 ORM 实例给上层，统一返回 Pydantic DTO。

## 数据表设计与 Alembic 迁移

所有表兼容 SQLite（`aiosqlite`）与 PostgreSQL（`asyncpg`），不使用方言专有类型；JSON 字段统一使用 SQLAlchemy `JSON`；时间统一 UTC `DateTime(timezone=True)`；金额统一 `Numeric(18, 8)`（映射 Python `Decimal`）。

### 1. 表 `tenants`
| 字段 | 类型 | 约束 / 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(64)` | PK | `ten_` + 32 位十六进制 UUID |
| `name` | `String(128)` | NOT NULL | 租户名称 |
| `default_compliance_level` | `String(32)` | NOT NULL, default `'L1_PUBLIC'` | `L1_PUBLIC` / `L2_INTERNAL` / `L3_CONFIDENTIAL` |
| `safety_policy` | `JSON` | NOT NULL, default `{}` | 预留给 Phase 3 安全护栏策略 |
| `status` | `String(16)` | NOT NULL, default `'active'` | `active` / `disabled` |
| `created_at` | `DateTime(timezone=True)` | NOT NULL | UTC 创建时间（由 `Clock` 注入） |

- **索引**：`ix_tenants_created_id (created_at, id)`（支撑游标分页）。

### 2. 表 `cost_centers`
| 字段 | 类型 | 约束 / 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(64)` | PK | `cc_` + 32 位十六进制 UUID |
| `tenant_id` | `String(64)` | FK → `tenants.id`, NOT NULL | 所属租户 ID |
| `name` | `String(128)` | NOT NULL | 成本中心名称 |
| `monthly_budget` | `Numeric(18, 8)` | NULLABLE | 月度预算上限（`CNY`，`NULL` 表示不限） |
| `current_spend` | `Numeric(18, 8)` | NOT NULL, default `0` | 当前周期已消耗金额 |
| `limit_action` | `String(32)` | NOT NULL, default `'hard_limit'` | `hard_limit` / `alert_only` |
| `alert_thresholds` | `JSON` | NOT NULL, default `[80, 95]` | 软阈值告警百分比列表 |
| `created_at` | `DateTime(timezone=True)` | NOT NULL | UTC 创建时间 |

- **索引**：`ix_cost_centers_tenant_created_id (tenant_id, created_at, id)`（多租户隔离分页查询）。

### 3. 表 `virtual_keys`
| 字段 | 类型 | 约束 / 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `id` | `String(64)` | PK | `key_` + 32 位十六进制 UUID |
| `tenant_id` | `String(64)` | FK → `tenants.id`, NOT NULL | 所属租户 ID |
| `cost_center_id` | `String(64)` | FK → `cost_centers.id`, NOT NULL | 所属成本中心 ID |
| `name` | `String(128)` | NULLABLE | 便于运维识别的可选备注名 |
| `key_hash` | `String(64)` | UNIQUE, NOT NULL | 加盐 SHA-256 十六进制摘要（64 字符） |
| `key_prefix` | `String(32)` | NOT NULL | 脱敏前缀（如 `sk-maas-4c8a...`） |
| `allowed_models` | `JSON` | NOT NULL | 字符串列表，如 `["*"]` 或 `["qwen-14b-private"]` |
| `max_compliance_level` | `String(32)` | NOT NULL | `L1_PUBLIC` / `L2_INTERNAL` / `L3_CONFIDENTIAL` |
| `rpm_limit` | `Integer` | NULLABLE | 每分钟请求数上限（`NULL` 表示不限） |
| `tpm_limit` | `Integer` | NULLABLE | 每分钟 Token 数上限（`NULL` 表示不限） |
| `key_budget` | `Numeric(18, 8)` | NULLABLE | Key 级周期预算上限（预留给 Phase 2） |
| `status` | `String(16)` | NOT NULL, default `'active'` | `active` / `revoked` |
| `expires_at` | `DateTime(timezone=True)` | NULLABLE | 过期 UTC 时间（`NULL` 表示永不过期） |
| `created_at` | `DateTime(timezone=True)` | NOT NULL | UTC 创建时间 |

- **索引**：
  - `uq_virtual_keys_key_hash (key_hash)`：唯一索引，供 1.5 数据面鉴权 O(log N) 精确查询。
  - `ix_virtual_keys_tenant_created_id (tenant_id, created_at, id)`：按租户分页查询。
  - `ix_virtual_keys_cost_center_id (cost_center_id)`：按成本中心过滤。

### Alembic 迁移计划
- 新增单次迁移脚本 `migrations/versions/<rev>_add_tenant_cost_center_virtual_key.py`，`upgrade()` 依次创建 `tenants`、`cost_centers`、`virtual_keys` 及全部索引，`downgrade()` 按逆序删除三张表。
- 集成测试在临时 SQLite 上通过 Alembic 迁移或统一元数据初始化验证 Schema 一致性；生产环境严格通过 `alembic upgrade head` 执行。

## Decisions

### 1. 虚拟 Key 格式、加盐哈希与脱敏前缀（GW-02）
- **决策**：
  - 生成格式：`sk-maas-` + `secrets.token_hex(16)`（128-bit 密码学随机熵，32 位小写十六进制，总长 40 字符，无特殊 URL 字符干扰）。
  - 哈希算法：`hashlib.sha256(f"{salt}:{plaintext}".encode("utf-8")).hexdigest()`，其中 `salt` 来自 `Settings.key_hash_salt`（`MAAS_KEY_HASH_SALT`）。
  - 脱敏前缀：取明文前 12 字符 + `...`（即 `sk-maas-<4位hex>...`，如 `sk-maas-4c8a...`，与 PRD GW-02 示例一致）。
- **备选方案**：
  - *方案 B：每 Key 独立随机盐 + bcrypt/argon2*。虽然抗离线暴力破解更强，但数据面鉴权无法通过哈希索引直接查库（必须携带 `key_id` 才能查盐，破坏 OpenAI 标准单字符串 `sk-...` Bearer Token 体验），且高耗时哈希会劣化 `gateway_overhead_ms`。因为虚拟 Key 本身具备 128-bit 密码学高熵，全局服务端密钥盐 + SHA-256 既防彩虹表又支持唯一索引 O(1)/O(log N) 查询。
- **记录假设**：采用 128-bit `token_hex(16)` 随机段与全局 `MAAS_KEY_HASH_SALT`；生产环境部署时 MUST 将 `MAAS_KEY_HASH_SALT` 设为高熵随机值（而非 `.env.example` 中的默认值）。

### 2. 控制面列表分页采用键集游标分页（`limit` + `cursor`）
- **决策**：遵循 `AGENTS.md §7`，`GET /admin/v1/tenants`、`GET /admin/v1/cost-centers`、`GET /admin/v1/keys` 统一接受 `limit`（默认 20，范围 1–100）与可选 `cursor`（Base64URL 编码的 `created_at|id`），按 `(created_at DESC, id DESC)` 排序，响应返回 `{"data": [...], "next_cursor": <str|null>, "has_more": <bool>}`。
- **备选方案**：`OFFSET/LIMIT` 分页在深分页及并发插入时存在跳行/性能退化问题。
- **记录假设**：非法 `cursor` 返回 HTTP `400 Bad Request`（`error.code="invalid_cursor"`）。

### 3. 虚拟 Key 吊销采用幂等软状态更新而非物理删除
- **决策**：`POST /admin/v1/keys/{key_id}/revoke` 仅将 `status` 置为 `revoked`，重复吊销返回 HTTP `200 OK`；不提供物理删除端点。
- **理由**：后续 Phase 2 的 `usage_ledger` 与 `request_traces` 会外键引用 `key_id`，保留已吊销记录可保证账单与审计追溯完整；幂等语义简化运维脚本重试逻辑。
- **记录假设**：吊销接口对已处于 `revoked` 状态的 Key 幂等返回 `200 OK`。

### 4. Admin 鉴权依赖与 `1.3 add-model-admin-api` 的协同
- **决策**：所有 `/admin/v1/*` 路由统一依赖 `api/deps.py` 中的 `require_admin`（校验 `Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN>`，使用 `hmac.compare_digest` 防止时序攻击，失败抛出 `AuthenticationError(401, code="invalid_api_key")`）。若实现 1.4 时 1.3 尚未合入，则在 `api/deps.py` 按共享约定第 4 条提供完全一致的 `require_admin` 实现。
- **记录假设**：Admin 鉴权失败统一返回 HTTP `401`、`error.type="authentication_error"`、`error.code="invalid_api_key"`，与数据面鉴权错误格式保持一致。

### 5. `GET /admin/v1/keys` 与 `GET /admin/v1/cost-centers` 的租户隔离与过滤
- **决策**：Repository 层的查询方法支持可选 `tenant_id` 参数（当作为数据面或租户作用域查询时强制必填，控制面管理员全局排查时可按 `tenant_id` 过滤）；创建 `virtual_key` 时，Repository/Service 强制校验 `cost_center.tenant_id == tenant_id`，防止跨租户错绑成本中心。
- **记录假设**：成本中心属于其他租户时返回 HTTP `400`（`code="cost_center_tenant_mismatch"`），成本中心不存在时返回 HTTP `404`（`code="cost_center_not_found"`）。

## 热路径性能影响与缓存策略

- **对 `gateway_overhead_ms` 的影响**：本 Change 仅包含控制面管理端点（`/admin/v1/*`），不介入 `/v1/chat/completions` 或 `/v1/models` 数据面热路径，因此对数据面 `gateway_overhead_ms`（目标 P99 < 30ms）**无额外延迟开销**。
- **为 1.5 数据面热路径预留的缓存衔接**：
  - `virtual_keys.key_hash` 建立唯一索引，`GatewayService.get_key_by_hash(key_hash: str)` 直接走索引单行查询，避免全表扫描。
  - `GatewayService` 预留可选的吊销失效回调（如 `on_key_revoked: Callable[[str], None] | None`），供 `1.5` 注入进程内 TTL 缓存失效钩子，确保 Key 吊销后热路径缓存立即失效，无需修改本 Change 的核心业务逻辑。

## Risks / Trade-offs

- **[Risk] `MAAS_KEY_HASH_SALT` 变更会导致所有既有虚拟 Key 哈希无法匹配** → **Mitigation**：在 `.env.example` 与运维文档中明确 `MAAS_KEY_HASH_SALT` 为持久化关键密钥，不可随意轮换；如未来需轮换，可通过版本号前缀扩展哈希格式。
- **[Risk] 日志或异常堆栈意外打印明文 `api_key`** → **Mitigation**：Pydantic 创建响应模型与其他 DTO 严格分离；structlog 仅记录 `key_id`、`key_prefix`、`tenant_id`、`cost_center_id`，禁止记录 `api_key` 或 `key_hash`；单元测试显式断言日志输出不含明文 Key。
- **[Risk] SQLite 与 PostgreSQL 对时区及 `Numeric` 精度处理差异** → **Mitigation**：SQLite 返回 naive datetime 时在 Repository/ORM 边界统一规范为 UTC aware datetime；所有金额与预算测试使用 `Decimal` 精确比较，并在集成测试中覆盖 SQLite 读写往返。

## Migration Plan

1. 执行 `uv run alembic upgrade head` 创建 `tenants`、`cost_centers`、`virtual_keys` 三张表及索引。
2. 部署包含新控制面路由的网关版本，确认环境变量已配置强随机值的 `MAAS_ADMIN_MASTER_TOKEN` 与 `MAAS_KEY_HASH_SALT`。
3. **回滚策略**：若需回滚且无生产数据依赖，执行 `uv run alembic downgrade -1` 删除三张表并回退应用版本。
