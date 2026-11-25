# Proposal: 平台管理员可以在 `config/models.yaml` 中声明纳管模型，从而在网关启动时自动完成模型注册

## Why

- **用户故事**：**平台管理员**可以在 `config/models.yaml` 中声明纳管模型（包含元数据、能力矩阵、计费单价、部署位置与合规等级），从而在网关启动时自动完成模型注册并生成进程内只读缓存快照，为后续控制面管理、数据面鉴权列举与推理代理提供统一、可审计、低延迟的模型目录。
- **问题与时机**：在 `1.1 add-gateway-bootstrap` 建立起可运行的网关骨架与数据库基础设施后，系统尚未具备任何纳管模型的持久化存储与初始化同步机制。通过声明式配置文件 `config/models.yaml` 驱动启动同步，既能将私有 RTX 4090 vLLM 节点（如 `qwen-14b-private`）与外部云模型 API 纳入版本受控的配置基线，又能确保上游密钥仅以环境变量引用（`api_key_ref`）形式声明，避免明文密钥入库或提交至 Git。
- **关联需求与阶段**：对应 PRD **REG-01**、**REG-02**、**REG-03**、**REG-04**、**REG-06（启动配置同步部分）**，属于 **Phase 1（最小闭环网关 MVP，路线图 1.2）**，依赖 `1.1 add-gateway-bootstrap`。

## What Changes

- 建立 `model_registry` 数据库表及对应 Alembic 迁移脚本，持久化存储模型元数据（REG-01）、能力矩阵与质量/延迟基线（REG-02）、计费单价与币种（REG-03）、部署位置与合规等级（REG-04）及初始状态字段。
- 定义 `config/models.yaml` 声明式配置格式与启动校验规则，并提供默认初始配置模板（含本地 RTX 4090 vLLM 示例与外部云模型注释示例，禁止明文密钥）。
- 实现启动时配置同步机制（幂等 upsert）：在应用 lifespan 启动阶段读取 `MAAS_MODELS_CONFIG` 指向的 YAML 文件，校验并同步模型记录到数据库；配置文件格式非法或字段不合规时 fail-fast 阻止启动。
- 实现 `RegistryService` 进程内只读快照缓存（`get_model(model_id)` / `list_models()`），启动同步完成后构建不可变快照，写操作后刷新快照，确保后续热路径查询不访问数据库。
- 实现上游密钥引用解析工具（`core/security.resolve_secret_ref()`），按环境变量名运行时解析密钥且不在日志或异常中泄露明文。

## Out of Scope

- **不实现 Admin API 热更新与管理端点**（`GET/POST/PATCH/DELETE /admin/v1/models` 及 `require_admin` 鉴权）：归属 `1.3 add-model-admin-api`（REG-06 热更新部分）。
- **不实现数据面模型列举接口**（`GET /v1/models` 与虚拟 Key 权限过滤）：归属 `1.5 add-virtual-key-model-listing`。
- **不实现后台周期健康检查与自动熔断**（定时探测上游并自动切换为 `degraded`）：归属 `1.11 add-model-health-check`（REG-05）。本 Change 仅在数据模型中预留 `health_status` 字段（默认 `active`）。
- **不实现智能路由、策略组（`auto`）、计费账单与安全护栏**：分别归属 Phase 2/3。
- **遵守 PRD §1.3 非目标**：不自研底层推理引擎，不包含管理后台前端 UI、在线支付、模型微调或 K8s GPU 调度。

## Capabilities

### New Capabilities
- `model-registry`: 纳管模型的声明式配置模型、启动幂等同步、结构化元数据持久化（能力矩阵、计费单价、部署位置与合规等级）、进程内只读快照查询以及上游密钥环境变量引用解析。

### Modified Capabilities
<!-- 无既有 capability 变更 -->

## Impact

- **对外 API 变更**：无新增或变更任何 HTTP 对外端点（`/v1/*` 与 `/admin/v1/*` 均无变动）。
- **数据库 Schema 变更**：新增 `model_registry` 表（含主键 `model_id` 及按 `health_status`、`compliance_level`、`provider` 的查询索引），需新增 1 个 Alembic 迁移脚本，兼容 SQLite 与 PostgreSQL；金额字段使用 `Numeric(18, 8)`。
- **新增第三方依赖**：无（`pyyaml`、`pydantic`、`sqlalchemy[asyncio]`、`alembic` 已在 `pyproject.toml` 中声明）。
- **配置与代码影响**：
  - 新增 `config/models.yaml` 初始配置文件；`MAAS_MODELS_CONFIG` 已在 `.env.example` 中定义（默认值 `config/models.yaml`）。
  - 新增 `src/maas_gateway/modules/registry/`（`schemas.py`、`models.py`、`repository.py`、`service.py`、`loader.py`）。
  - 扩展 `src/maas_gateway/core/security.py`（`resolve_secret_ref`）、`src/maas_gateway/core/config.py`（`models_config` 配置项）与 `src/maas_gateway/main.py`（lifespan 启动同步并挂载 `RegistryService`）。
  - 新增对应单元测试与集成测试（`tests/unit/`、`tests/integration/`）。
