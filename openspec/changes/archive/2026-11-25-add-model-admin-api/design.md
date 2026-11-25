# Design: add-model-admin-api

## Context

Change 1.1（`add-gateway-bootstrap`）建立了应用工厂 `create_app()`、全局 `MaasError` 异常处理（OpenAI 错误格式）、`trace_id` 中间件、`Settings`（含 `MAAS_ADMIN_MASTER_TOKEN`）和异步 SQLAlchemy 会话管理；Change 1.2（`add-model-registry-config-sync`）建立了 `model_registry` 数据表、ORM 模型、`RegistryRepository`、`RegistryService` 及其进程内只读快照（`get_model(model_id)` / `list_models()`）和启动时 YAML 同步。

本 Change（1.3）在此基础上为 `model-registry` 补齐控制面 Admin API（`/admin/v1/models`），实现无需重启的在线模型增删改查与热更新，并为整个控制面建立统一的 `require_admin` 鉴权依赖。动机见 `proposal.md`，外部行为契约见 `specs/model-registry/spec.md`。

## Goals / Non-Goals

**Goals:**
- 建立可复用的控制面 Admin Master Token 鉴权依赖（`require_admin`），与数据面虚拟 Key 体系完全隔离。
- 提供符合 OpenAI 错误格式与 `X-Maas-Trace-Id` 约定的 `/admin/v1/models` 全套 CRUD 与游标分页查询接口。
- 保证写操作提交后立即原子刷新 `RegistryService` 内存快照，热路径读取零查库、无锁、零重启生效。
- 严格遵守 AGENTS.md 分层依赖：`api/admin/models.py` 仅做参数解析、依赖注入与响应组装，业务逻辑全部收口在 `RegistryService`。

**Non-Goals:**
- 不实现手动或周期健康探测（留给 Change 1.11 `add-model-health-check`）。
- 不实现数据面 `GET /v1/models` 与虚拟 Key 权限裁剪（留给 Change 1.5）。
- 不反向修改 `config/models.yaml`，也不实现多实例 Redis Pub-Sub 快照广播（留待 Phase 3）。

## 代码落位与分层架构

严格遵循 `api → modules/*/service → modules/*/repository → core` 分层约束（AGENTS.md §4）：

| 文件路径 | 职责 |
| :--- | :--- |
| `src/maas_gateway/core/errors.py` | 复用已有 `MaasError` 层级；如 1.1 未定义则补充 `AuthenticationError`（401，`authentication_error`）、`NotFoundError`（404，`invalid_request_error`）、`ConflictError`（409，`invalid_request_error`）与 `InvalidRequestError`（400，`invalid_request_error`）。 |
| `src/maas_gateway/api/deps.py` | 新增 `require_admin` FastAPI 依赖：解析 `Authorization: Bearer <token>`，使用 `hmac.compare_digest` 校验 `settings.admin_master_token`；新增 `get_registry_service` 依赖从 `app.state.registry_service` 获取单例服务。 |
| `src/maas_gateway/modules/registry/schemas.py` | 扩展控制面 DTO：`ModelCreateRequest`、`ModelUpdateRequest`（`extra="forbid"`，全可选字段）、`ModelResponse`（金额使用 `Decimal`，仅含 `api_key_ref`）、`ModelListQuery`（`limit`/`cursor`/过滤枚举）、`ModelListResponse`（`data`/`has_more`/`next_cursor`）。 |
| `src/maas_gateway/modules/registry/repository.py` | 扩展异步 CRUD 方法：`get_by_id`、`list_paginated`（按 `model_id ASC` + 过滤条件 + `limit + 1` 判定 `has_more`）、`create`、`update`、`delete`。 |
| `src/maas_gateway/modules/registry/service.py` | 扩展写路径方法：`create_model`、`get_model_detail`、`list_models_paginated`、`update_model`、`delete_model`；在写事务提交后通过串行化锁刷新只读内存快照（`refresh_snapshot()`）。 |
| `src/maas_gateway/api/admin/__init__.py` | 聚合 `/admin/v1` 路由（统一挂载 `dependencies=[Depends(require_admin)]`），便于 1.4+ 挂载 tenants/keys 等控制面子路由。 |
| `src/maas_gateway/api/admin/models.py` | 定义 `POST /`、`GET /`、`GET /{model_id}`、`PATCH /{model_id}`、`DELETE /{model_id}` 路由函数，零业务逻辑，全部委托 `RegistryService`。 |
| `src/maas_gateway/main.py` | 在 `create_app()` 中注册 `admin_router`（前缀 `/admin/v1`）。 |

## Decisions

### 决策 1：Admin Master Token 鉴权方式
- **选择**：在 `api/deps.py` 实现 `require_admin`，从 `Settings.admin_master_token`（环境变量 `MAAS_ADMIN_MASTER_TOKEN`）读取密钥；检查请求头是否严格为 `Bearer <token>` 格式，且服务端配置非空，使用 `hmac.compare_digest(provided.encode(), expected.encode())` 常量时间比对。失败抛出 `AuthenticationError(code="invalid_admin_token")`（HTTP 401）。
- **备选**：使用 JWT 或将 Admin 权限作为特殊 VirtualKey 存入 `virtual_keys` 表。
- **理由**：PRD §5.2 与 AGENTS.md §5.4 明确要求控制面使用独立的 Master Token 体系、与数据面虚拟 Key 隔离；常量时间比对防止时序侧信道攻击，且不引入额外状态与依赖。日志与错误消息中绝不记录提交的 Token 明文。

### 决策 2：热更新与进程内快照一致性（Copy-on-Write + 写串行锁）
- **选择**：`RegistryService` 内部维护不可变映射 `_snapshot: MappingProxyType[str, ModelSpec]`（或只读 `dict` 引用替换），同时维护一个 `asyncio.Lock`（`_write_lock`）保护「数据库写事务提交 → 重新加载快照并原子替换 `_snapshot` 引用」的临界区。
- **备选**：
  1. 每次读请求直接查库（破坏热路径 P99 < 30ms 目标）。
  2. 在内存 dict 上原地增删改（若 DB 事务与内存更新顺序不一致或并发 PATCH 交错，易导致 DB 与内存漂移）。
- **理由**：在 `_write_lock` 内先 `await session.commit()`，成功后全量（模型数量通常为十到数百级）或基于提交结果刷新生成新快照并原子替换引用；若校验失败或 DB 抛出异常（如 `IntegrityError` 主键冲突），事务回滚且 `_snapshot` 不变，彻底消除脏读与并发写乱序覆盖。

### 决策 3：游标分页（`limit` + `cursor`）实现
- **选择**：基于 `model_id` 字典序升序（`ORDER BY model_id ASC`）实现 keyset pagination。`cursor` 为 URL-safe Base64 编码的 JSON `{"last_model_id": "<id>"}`；查询时使用 `WHERE model_id > last_model_id LIMIT (limit + 1)`，若返回条数 `> limit` 则 `has_more = True` 并用第 `limit` 条的 `model_id` 生成 `next_cursor`，否则 `has_more = False`、`next_cursor = None`。解码失败或结构非法的 `cursor` 统一返回 400 `invalid_request`。
- **备选**：`OFFSET/LIMIT` 分页或直接暴露明文 `model_id` 作为游标。
- **理由**：AGENTS.md §7 明确要求列表接口支持 `limit` + `cursor` 分页；Keyset 分页在数据并发增删时不跳行、性能稳定，且 Base64 不透明游标便于未来扩展排序键而不破坏客户端兼容性。

### 决策 4：PATCH 部分更新语义与字段校验
- **选择**：`ModelUpdateRequest` 使用 Pydantic v2 `ConfigDict(extra="forbid")`，所有可更新字段默认为 `None`，通过 `model_dump(exclude_unset=True)` 获取调用方显式传入的字段集合。若显式传入 `model_id` 或未知字段，由于 `extra="forbid"` 会触发校验错误，由全局 `RequestValidationError` 处理器转换为 HTTP 400 + OpenAI 错误格式（`type: "invalid_request_error"`, `code: "invalid_request"`）。若对不可空字段显式传入 `null`（如 `{"context_window": null}`）同样校验失败返回 400。
- **备选**：使用 `PUT` 全量覆盖，或允许忽略未知字段。
- **理由**：PRD §5.2 明确使用 `PATCH /admin/v1/models/{model_id}`；`extra="forbid"` 可防止管理员拼写错误字段名（如 `status` 误写或尝试改 `model_id`）被静默忽略而造成线上误配置。

### 决策 5：金额精度与 `api_key_ref` 安全序列化
- **选择**：`input_price_per_1m` 与 `output_price_per_1m` 在 Pydantic DTO 中类型为 `Decimal`（校验 `>= Decimal("0")`），ORM 映射为 `Numeric(18, 8)`；响应 JSON 中序列化为字符串形式（如 `"1.50000000"` 或精确十进制字符串），避免客户端 JSON 解析器产生浮点误差。响应 DTO 仅包含 `api_key_ref` 字段，永不调用 `resolve_secret_ref()`。
- **备选**：返回 JSON float。
- **理由**：严格遵循 AGENTS.md §5.6（禁止 float 计算金额）与 §5.3（密钥仅以引用形式存储与传输）。

### 决策 6：DELETE 物理删除与未来外键兼容
- **选择**：Phase 1 `DELETE /admin/v1/models/{model_id}` 执行物理删除（从 `model_registry` 删除记录并刷新快照），返回 `204 No Content`。
- **备选**：将 `DELETE` 实现为软删除（仅改 `health_status = "disabled"`）。
- **理由**：PRD 已明确 `PATCH` 支持将 `health_status` 切换为 `disabled` 用于业务下线；`DELETE` 执行真实删除可清除误注册/废弃测试模型，语义清晰且符合 REST 预期（删除后 `GET` 返回 404）。Phase 2 引入 `usage_ledger` / `request_traces` 外键时，可在对应 Change 中按需选择外键约束策略（如存在历史流水时拒绝物理删除返回 409 并提示使用 `PATCH disabled`）。

## 数据表、索引与 Alembic 迁移计划

- **复用的数据表**：直接复用 Change 1.2 建立的 `model_registry` 表，本 Change **不新增表、不修改列、无需新增 Alembic 迁移脚本**。
- **关键字段与类型核对**（与 PRD §4 ER 图及 AGENTS.md §5.6 对齐）：
  - 主键：`model_id` (`String`, PK) — 天然支持 `ORDER BY model_id ASC` 与 `model_id > :cursor` 索引扫描。
  - 上游连接：`provider`、`upstream_model`、`api_base`、`api_key_ref`。
  - 容量与能力：`context_window` (`Integer`)、`max_output_tokens` (`Integer`)、`capabilities` (`JSON`)、`quality_tier` (`Integer`)、`baseline_ttft_ms` (`Integer`)。
  - 定价：`input_price_per_1m` (`Numeric(18, 8)`)、`output_price_per_1m` (`Numeric(18, 8)`)、`currency` (`String`, 默认 `"CNY"`)。
  - 部署与合规：`deployment_region`、`deployment_type`、`compliance_level`、`health_status`。
  - 时间戳：`created_at`、`updated_at`（UTC 带时区，通过 `core/clock.py` 注入时钟生成）。
- **SQLite / PostgreSQL 兼容性**：`list_paginated` 仅使用标准 SQL `WHERE`、`ORDER BY model_id ASC`、`LIMIT`，以及 `JSON` 列存储 `capabilities`，完全兼容 SQLite (`aiosqlite`) 与 PostgreSQL (`asyncpg`)。

## 热路径性能影响与缓存策略

- **数据面热路径影响**：零负面影响（`gateway_overhead_ms` 增量 ≈ 0 ms）。数据面（1.5 `/v1/models`、1.6 `/v1/chat/completions` 等）继续通过 `RegistryService.get_model()` / `list_models()` 读取进程内只读快照，**不访问数据库、不获取 `_write_lock`**（Python 引用读取在单进程事件循环中原子完成）。
- **控制面写路径开销**：Admin CRUD 属于低频运维操作，写库后刷新内存快照（假设纳管模型 < 500 个，单次查询 < 5 ms）在可接受范围内；`GET /admin/v1/models` 列表查询直接查库（带过滤与分页），确保管理端始终读取持久化权威状态。

## Risks / Trade-offs

- **[多实例部署下热更新不同步]** → Phase 1 为单实例 MVP，进程内刷新强一致；在 Phase 3 生产化（多实例）时，可基于 Redis Pub-Sub 或短周期版本轮询触发各实例调用 `refresh_snapshot()`，无需改动 Admin API 契约。
- **[数据库写成功但刷新快照异常]** → 若 DB 提交后加载快照因瞬时连接中断失败，记录 `error` 级别结构化日志并重试一次；同时确保对外返回 500 前不破坏已有 `_snapshot`。
- **[服务重启后 `config/models.yaml` 同步覆盖 Admin API 修改]** → 依赖 1.2 的启动同步策略（upsert 或仅插入不存在模型）；本设计假设 1.2 启动同步对 DB 中已存在的模型按既定策略处理，Admin API 变更持久化在 DB 中。
- **[`MAAS_ADMIN_MASTER_TOKEN` 使用默认占位值 `change-me`]** → `.env.example` 中为 `change-me`，运维部署生产环境时需替换；当未配置（空字符串）时 `require_admin` 默认拒绝所有请求（fail-closed）。
- **[并发重复注册同一 `model_id`]** → 除 Service 层前置存在性检查外，同时捕获数据库 `IntegrityError` 统一映射为 `ConflictError`（409 `model_already_exists`），避免并发竞态返回 500。

## 重要假设

1. **依赖 1.1 全局校验错误处理**：假设 Change 1.1 已将 FastAPI `RequestValidationError` 统一转换为 OpenAI 错误格式（HTTP `400`、`type: "invalid_request_error"`、`code: "invalid_request"`）；若 1.1 默认返回 422，则在实现本 Change 时确认或复用 `core/errors.py` 的全局处理器以对齐 AGENTS.md §5.5。
2. **依赖 1.2 `RegistryService` 快照接口**：假设 1.2 已在 `app.state.registry_service` 挂载 `RegistryService` 并提供 `get_model(model_id)`、`list_models()` 与 `refresh_snapshot()`（或同类刷新方法）。
3. **不回写 `config/models.yaml`**：Admin API 变更以数据库为权威状态并刷新内存快照，不修改磁盘上的 YAML 文件。
4. **价格字段序列化精度**：`input_price_per_1m` / `output_price_per_1m` 在 API 响应中以十进制字符串返回，调用方请求时可传数字或十进制字符串，后端统一解析为 `Decimal`。
5. **模型状态手工切换**：管理员可通过 `PATCH /admin/v1/models/{model_id}` 手工将 `health_status` 在 `active` / `degraded` / `disabled` 间切换，以支持紧急摘流与恢复。
