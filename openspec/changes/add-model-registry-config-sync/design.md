# Design

## Context

本设计实现路线图 **1.2 `add-model-registry-config-sync`**（动机与范围见 [proposal.md](./proposal.md)，行为契约见 [specs/model-registry/spec.md](./specs/model-registry/spec.md)）。

基于 `1.1 add-gateway-bootstrap` 已建立的应用骨架（`main.create_app()` + lifespan、`core/config.py`、`core/errors.py`、`core/logging.py`、`core/clock.py`、`core/db.py` 与 `migrations/`）以及 `openspec/roadmap.md` 中的「Phase 1 跨 Change 共享设计约定」，本 Change 建立 `model-registry` 模块的数据持久化、启动配置同步、进程内只读快照与上游密钥引用解析能力，供后续 `1.3 add-model-admin-api`、`1.5 add-virtual-key-model-listing`、`1.6 add-chat-completions-proxy`、`1.11 add-model-health-check` 及 Phase 2 Router 直接复用。

## Goals / Non-Goals

**Goals:**
- 建立同时兼容 SQLite 与 PostgreSQL 的 `model_registry` 表及 Alembic 迁移脚本。
- 通过 `config/models.yaml` 实现声明式、原子性、幂等的启动模型同步，并在配置异常时 fail-fast。
- 在 `RegistryService` 中维护不可变进程内只读快照，为数据面热路径提供 O(1) 零数据库查询开销的模型元数据读取。
- 在 `core/security.py` 中提供统一、防泄露的 `resolve_secret_ref()`，供后续 Adapter/上游调用层按需解析密钥。

**Non-Goals:**
- 不实现 `/admin/v1/models` HTTP 路由与 `require_admin` 鉴权（归属 1.3）。
- 不实现 `/v1/models` 数据面端点与虚拟 Key 过滤（归属 1.5）。
- 不实现后台周期健康探测与熔断任务（归属 1.11），本设计仅落库并暴露 `health_status` 字段。
- 不实现多实例间缓存广播（Phase 1 单实例启动同步与 1.3 单实例写后刷新即可；多实例实时同步将在 Phase 3 Redis 化时统一扩展）。

## Architecture & Code Placement

严格遵守 `AGENTS.md` §4 分层依赖规则（`api → pipeline → modules/*/service → modules/*/repository → core`，`core` 反向零依赖）：

| 文件路径 | 职责说明 |
| :--- | :--- |
| `config/models.yaml` | 初始纳管模型声明文件模板（含本地 RTX 4090 `qwen-14b-private` 示例及外部云模型注释示例，禁止任何明文密钥） |
| `src/maas_gateway/core/config.py` | 在 `Settings` 中声明 `models_config: str = "config/models.yaml"`（对应 `MAAS_MODELS_CONFIG`） |
| `src/maas_gateway/core/security.py` | 提供 `resolve_secret_ref(ref: str \| None) -> str \| None` 与环境变量名格式校验，隔离 `os.environ` 访问且不记录明文 |
| `src/maas_gateway/modules/registry/__init__.py` | 导出对外契约（`RegistryService`、`ModelRecord` 及枚举） |
| `src/maas_gateway/modules/registry/schemas.py` | Pydantic v2 不可变 DTO（`frozen=True`）：`ProviderType`、`DeploymentType`、`ComplianceLevel`、`HealthStatus`、`ModelCapabilities`、`ModelRecord`、`ModelsConfigFile` |
| `src/maas_gateway/modules/registry/models.py` | SQLAlchemy 2.0 异步 ORM 模型 `ModelRegistryORM`（`__tablename__ = "model_registry"`） |
| `src/maas_gateway/modules/registry/repository.py` | 异步数据访问层 `RegistryRepository`：`upsert_many()`、`list_all()`、`get_by_id()`，不暴露给其他模块 |
| `src/maas_gateway/modules/registry/loader.py` | YAML 加载与校验模块：`load_models_config(path: Path) -> list[ModelRecord]`（`yaml.safe_load` + 重复 `model_id` 检测 + Pydantic 校验） |
| `src/maas_gateway/modules/registry/service.py` | 模块唯一对外入口 `RegistryService`：`sync_from_config()`、`refresh_snapshot()`、`get_model(model_id)`、`list_models()` |
| `src/maas_gateway/main.py` | 在 `lifespan` 启动阶段通过 `asyncio.to_thread` 读取配置文件、执行 `RegistryService.sync_from_config()`（若 `models_config` 为空则仅执行 `refresh_snapshot()`），并将实例挂载至 `app.state.registry_service` |
| `migrations/versions/<rev>_create_model_registry.py` | Alembic 迁移脚本，创建/回滚 `model_registry` 表及索引 |

### `config/models.yaml` 结构约定

```yaml
models:
  - model_id: qwen-14b-private
    provider: vllm
    upstream_model: Qwen2.5-14B-Instruct-AWQ
    api_base: http://127.0.0.1:8000/v1
    api_key_ref: VLLM_LOCAL_API_KEY
    context_window: 8192
    max_output_tokens: 4096
    capabilities:
      chat: true
      streaming: true
      tool_calling: true
      json_schema: true
      vision: false
      reasoning: false
    quality_tier: 4
    baseline_ttft_ms: 350
    input_price_per_1m: "0.00000000"
    output_price_per_1m: "0.00000000"
    currency: CNY
    deployment_region: cn-xinjiang-private
    deployment_type: private_gpu
    compliance_level: L3_CONFIDENTIAL
    health_status: active
```

## Database Schema & Migration Plan

### 表 `model_registry`

| 字段名 | 类型（SQLAlchemy / DB） | 约束与默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `model_id` | `String(128)` | `PK`, `NOT NULL` | 对外暴露模型唯一标识 |
| `provider` | `String(32)` | `NOT NULL`, `INDEX` | 上游厂商/引擎类型（如 `vllm`/`sglang`/`openai`/`anthropic`/`deepseek`/`openai_compatible`） |
| `upstream_model` | `String(256)` | `NOT NULL` | 上游推理引擎实际模型名 |
| `api_base` | `String(512)` | `NOT NULL` | 上游 API 基础 URL |
| `api_key_ref` | `String(128)` | `NULL` | 上游密钥环境变量名引用（无密钥可为 `NULL`） |
| `context_window` | `Integer` | `NOT NULL` | 最大上下文窗口 Token 数（> 0） |
| `max_output_tokens` | `Integer` | `NOT NULL` | 最大输出 Token 数（> 0 且 <= `context_window`） |
| `capabilities` | `JSON` | `NOT NULL` | 6 项布尔能力对象（`chat`/`streaming`/`tool_calling`/`json_schema`/`vision`/`reasoning`） |
| `quality_tier` | `Integer` | `NOT NULL` | 质量等级（1–5） |
| `baseline_ttft_ms` | `Integer` | `NOT NULL` | 基线首字延迟（ms，> 0） |
| `input_price_per_1m` | `Numeric(18, 8)` | `NOT NULL`, default `0` | 每百万输入 Token 单价（`Decimal`） |
| `output_price_per_1m` | `Numeric(18, 8)` | `NOT NULL`, default `0` | 每百万输出 Token 单价（`Decimal`） |
| `currency` | `String(8)` | `NOT NULL`, default `'CNY'` | 计费币种 |
| `deployment_region` | `String(64)` | `NOT NULL` | 部署区域标识 |
| `deployment_type` | `String(32)` | `NOT NULL` | `private_gpu` 或 `public_api` |
| `compliance_level` | `String(32)` | `NOT NULL`, `INDEX` | `L1_PUBLIC` / `L2_INTERNAL` / `L3_CONFIDENTIAL` |
| `health_status` | `String(16)` | `NOT NULL`, default `'active'`, `INDEX` | `active` / `degraded` / `disabled` |
| `created_at` | `DateTime(timezone=True)` | `NOT NULL` | UTC 创建时间（由 `core/clock.py` 注入） |
| `updated_at` | `DateTime(timezone=True)` | `NOT NULL` | UTC 更新时间（由 `core/clock.py` 注入） |

- **索引设计**：主键 `pk_model_registry (model_id)`；辅助索引 `ix_model_registry_health_status (health_status)`、`ix_model_registry_compliance_level (compliance_level)`、`ix_model_registry_provider (provider)`，满足后续列举可用模型、合规硬过滤与按厂商筛选。
- **跨库兼容性**：金额使用 `Numeric(18, 8)`，能力矩阵使用通用 `JSON` 类型，不使用 PostgreSQL 专有 `JSONB`/`ENUM` 方言语法；SQLite 下通过 SQLAlchemy `Numeric(asdecimal=True)` 确保读写均为 `Decimal`。
- **Alembic 迁移计划**：
  - `upgrade()`：创建 `model_registry` 表及 3 个辅助索引。
  - `downgrade()`：删除索引并 `drop_table("model_registry")`。
  - 部署步骤：先运行 `uv run alembic upgrade head`，再启动网关完成 `config/models.yaml` 同步；回滚时停服并执行 `uv run alembic downgrade -1`。

## Decisions

### 1. 进程内只读快照采用「冻结 DTO + 原子引用替换」
- **决策**：`RegistryService` 持有 `_snapshot_map: MappingProxyType[str, ModelRecord]` 与 `_snapshot_list: tuple[ModelRecord, ...]`，其中 `ModelRecord` 与 `ModelCapabilities` 均设置 Pydantic `ConfigDict(frozen=True)`。写操作提交事务后重新查询全表并原子替换两个引用。
- **理由**：热路径 `get_model(model_id)` 为 O(1) 字典读取、`list_models()` 直接返回不可变元组，完全无锁、无深拷贝、无 DB IO，且静态类型与运行时均阻止调用方意外篡改缓存。
- **备选方案**：
  - *每请求查库*：违反热路径不查库约定，高并发下放大 SQLite/PG 延迟。
  - *TTL 缓存*：写操作后存在短暂脏读窗口，且过期时仍会触发热路径查库。

### 2. 启动配置同步采用「单事务非破坏性 Upsert」
- **决策**：启动时在单个数据库事务内按 `model_id` 对配置文件声明的模型执行 upsert（已存在则更新所有配置字段并刷新 `updated_at`，保留原 `created_at`；不存在则插入），**不删除**数据库中未出现在 YAML 中的模型。
- **理由**：后续 `1.3 add-model-admin-api` 将支持运行时动态注册模型；非破坏性 upsert 可保证网关重启时既同步配置基线，又不误删通过 Admin API 动态注册的模型；单事务确保任一环节异常时整体回滚，不留脏数据。
- **备选方案**：
  - *全量替换（删除不在 YAML 中的记录）*：会导致 Admin API 动态创建的模型在重启后丢失，且可能破坏 `usage_ledger` / `request_traces` 的外键引用。

### 3. `api_key_ref` 强制环境变量名格式校验，启动期不强求所有上游环境变量就绪
- **决策**：配置校验阶段对非空 `api_key_ref` 校验正则 `^[A-Z_][A-Z0-9_]*$`，防止运维误将明文密钥（如 `sk-xxx`）直接写入 `config/models.yaml`；运行时在 `core/security.resolve_secret_ref()` 中按需读取环境变量，缺失或为空时抛出明确配置错误（仅包含变量名，不泄露值）。
- **理由**：避免仅因某一个备用云模型未配置密钥就导致整个网关（包括本地私有 RTX 4090 模型）无法启动，同时彻底杜绝明文密钥落盘。
- **备选方案**：
  - *启动时强制校验所有 `api_key_ref` 对应环境变量均已设置*：在仅启用私有模型、保留云模型配置模板的场景下过于僵硬。

### 4. 配置文件路径为空与文件缺失的区分策略
- **决策**：当 `MAAS_MODELS_CONFIG` 显式为空字符串（`""`）时跳过文件同步，仅从数据库加载既有模型构建快照；当 `MAAS_MODELS_CONFIG` 非空但文件不存在、YAML 语法错误、存在重复 `model_id` 或字段校验失败时，启动阶段 fail-fast 抛出异常终止启动。
- **理由**：既支持纯数据库/Admin API 管理的部署方式，又能第一时间暴露路径拼写错误或容器卷挂载遗漏，避免网关“静默空库启动”。

### 5. `L3_CONFIDENTIAL` 合规与部署类型交叉校验
- **决策**：在 `ModelRecord` 的 Pydantic `model_validator` 中强制校验：若 `compliance_level == ComplianceLevel.L3_CONFIDENTIAL`，则 `deployment_type` MUST 为 `DeploymentType.PRIVATE_GPU`，否则校验失败。
- **理由**：将 PRD REG-04「机密数据强制私有部署不出域」前置为数据入库不变量，避免错误配置进入注册表后给路由层带来合规风险。

### 6. 异步启动不阻塞事件循环
- **决策**：`lifespan` 中通过 `await asyncio.to_thread(load_models_config, path)` 读取并解析 YAML 文件，避免在异步上下文中执行同步磁盘 IO（同时满足 `AGENTS.md` §5.2 与 ruff `ASYNC` 规则）。

## Hot-Path Performance Impact

- **对 `gateway_overhead_ms` 的影响**：`RegistryService.get_model()` 与 `list_models()` 完全运行在进程内存中，单次查询耗时 < 0.05 ms，对 P99 < 30 ms 的网关附加延迟预算几乎零占用。
- **内存占用**：单条冻结 `ModelRecord` 约 1–2 KB，即便纳管数百个模型，快照总内存占用仍不足 1 MB。
- **写后刷新开销**：仅在启动或管理面写操作发生时全表拉取并重建快照，频率极低且不在数据面请求路径上。

## Risks / Trade-offs

- **[SQLite Numeric 精度回读差异]** → SQLite 底层以 affinity 存储数值，ORM 需显式使用 `Numeric(18, 8, asdecimal=True)`，并在集成测试中覆盖 `0.12345678` 等 8 位小数往返断言，必要时在自定义 `TypeDecorator` 中统一以字符串/Decimal 序列化确保 SQLite 与 PostgreSQL 行为完全一致。
- **[YAML 浮点解析精度丢失]** → 若用户在 YAML 中未加引号书写 `input_price_per_1m: 0.12345678`，PyYAML 会先解析为 Python `float`。Pydantic 字段校验器中通过 `Decimal(str(v))` 转换并在文档/模板中推荐字符串书写，同时拒绝 `NaN`/`Infinity`。
- **[配置文件与 Admin API 并发/重启覆盖]** → 重启时 YAML 中已声明的 `model_id` 会覆盖数据库中同名记录的字段（幂等同步预期行为）；运维需明确「静态基线归 YAML、动态新增归 Admin API」的治理边界。
- **[多实例快照一致性（Phase 1 限制）]** → 进程内快照仅在本实例写操作后刷新；Phase 1 单实例部署无此问题，Phase 3 多实例部署将结合 Redis 通知或短周期刷新机制解决。

## Assumptions

1. `1.1 add-gateway-bootstrap` 已提供 `core/config.py`（`Settings`）、`core/db.py`（异步 `async_sessionmaker` 与 `Base`）、`core/clock.py`（可注入 UTC 时钟）、`core/errors.py`（`MaasError` 层级）及 `migrations/` Alembic 环境。
2. `provider` 枚举在 Phase 1 支持 `vllm`、`sglang`、`openai`、`anthropic`、`deepseek`、`openai_compatible`，与 PRD REG-01 及后续 Adapter 注册表保持一致。
3. 配置文件非空路径缺失时采用 fail-fast 策略，显式设置 `MAAS_MODELS_CONFIG=""` 可跳过文件同步。
4. `api_key_ref` 采用全大写下划线环境变量命名规范（`^[A-Z_][A-Z0-9_]*$`），以防止明文密钥误填；环境变量缺失在运行时解析阶段报错而非启动阶段阻断。
5. `health_status` 字段在本 Change 中落库并支持初始配置（默认 `active`），自动探测与熔断逻辑完全交由 `1.11 add-model-health-check` 实现。
