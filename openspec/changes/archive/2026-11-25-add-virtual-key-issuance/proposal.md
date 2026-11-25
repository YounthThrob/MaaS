# Proposal: 平台管理员可以为租户及成本中心签发和吊销虚拟 Key，从而让各业务方获得相互隔离、受控的访问凭证

## Why

在原生推理引擎（如单点 vLLM）之上直接暴露接口，无法区分不同业务线与团队的调用来源，也缺乏访问凭证的权限边界与生命周期控制。作为 **Phase 1（最小闭环网关 MVP）** 的核心身份基础，**平台管理员**需要能够先建立租户与成本中心层级，再为其签发、查询与吊销具备细粒度权限约束的虚拟 Key，从而让各业务方获得相互隔离、可审计且受控的访问凭证，为后续数据面鉴权（1.5）、对话代理（1.6）、限流（1.8）与成本核算（Phase 2）奠定数据与安全基础。

- **关联 PRD 需求编号**：`GW-01`、`GW-02`、`GW-03`（及 PRD §5.2 控制面 API）
- **所属阶段**：Phase 1（路线图编号 1.4，依赖 1.1 `add-gateway-bootstrap`）

## What Changes

- 建立三级多租户组织与凭证数据模型：`Tenant（租户） → CostCenter（成本中心） → VirtualKey（虚拟 Key）`，确保租户归属关系与数据查询隔离。
- 新增虚拟 Key 安全工具：使用密码学安全随机数生成 `sk-maas-<random>` 格式凭证，以加盐 SHA-256 哈希持久化存储并生成脱敏前缀；明文仅在签发响应中返回一次。
- 新增控制面管理 API（均需 Admin Master Token 鉴权）：
  - `POST /admin/v1/tenants`、`GET /admin/v1/tenants`：创建与分页查询租户。
  - `POST /admin/v1/cost-centers`、`GET /admin/v1/cost-centers`：创建与分页查询成本中心（强制归属租户校验）。
  - `POST /admin/v1/keys`、`GET /admin/v1/keys`、`POST /admin/v1/keys/{key_id}/revoke`：签发（含 `allowed_models`、`max_compliance_level`、`rpm_limit`、`tpm_limit`、`expires_at` 权限配置）、脱敏分页查询与吊销虚拟 Key。
- 在 `GatewayService` 中提供签发、吊销及按哈希检索虚拟 Key 的模块服务接口，供后续数据面鉴权 Change（1.5）直接复用。

## Capabilities

### New Capabilities

- `api-gateway`: 多租户与成本中心管理、虚拟 Key 安全签发（哈希存储与一次性明文返回）、细粒度权限属性配置及 Key 吊销能力。

### Modified Capabilities

<!-- 当前 openspec/specs/ 为空，无既有规范修改 -->

## Out of Scope

- **数据面虚拟 Key 鉴权与缓存**：`authenticate_virtual_key` 依赖、Key 进程内 TTL 缓存、以及 `GET /v1/models` / `POST /v1/chat/completions` 接口（由 1.5、1.6 负责）。
- **限流执行**：RPM / TPM 滑动窗口限流计数与 HTTP `429` 拦截（由 1.8 负责；本 Change 仅持久化限流阈值字段）。
- **计费与预算阻断**：Token 计量落账、成本中心/Key 预算预检、HTTP `402` 阻断与软阈值 Webhook 告警（由 Phase 2 负责；本 Change 仅建表并初始化预算相关字段）。
- **安全护栏策略执行与配置接口**：`GET/PUT /admin/v1/tenants/{id}/safety-policy` 及 PII/注入/内容审核逻辑（由 Phase 3 负责）。
- **非目标项（PRD §1.3）**：不包含管理后台前端 UI、在线支付充值对接或底层推理引擎改造。

## Impact

- **对外 API 变更**：
  - 新增 7 个控制面端点（均位于 `/admin/v1` 前缀，需 `Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN>` 鉴权，响应携带 `X-Maas-Trace-Id`，错误遵循 OpenAI 错误格式）：
    - `POST /admin/v1/tenants`、`GET /admin/v1/tenants`
    - `POST /admin/v1/cost-centers`、`GET /admin/v1/cost-centers`
    - `POST /admin/v1/keys`、`GET /admin/v1/keys`、`POST /admin/v1/keys/{key_id}/revoke`
- **数据库 Schema 变更**：
  - 新增 3 张表：`tenants`、`cost_centers`、`virtual_keys`（通过 Alembic 迁移管理，兼容 SQLite 与 PostgreSQL，金额字段采用 `Numeric(18, 8)`）。
- **新增第三方依赖**：无（复用现有 `pyproject.toml` 中的 FastAPI、Pydantic v2、SQLAlchemy 2.0、Alembic 及 Python 标准库 `secrets` / `hashlib` / `hmac`）。
- **受影响代码模块**：
  - `src/maas_gateway/core/security.py`（Key 生成、加盐 SHA-256 哈希、脱敏前缀）
  - `src/maas_gateway/modules/gateway/`（`models.py`、`schemas.py`、`repository.py`、`service.py`）
  - `src/maas_gateway/api/admin/`（租户、成本中心与 Key 路由）及 `src/maas_gateway/api/deps.py`（复用 `require_admin`）
  - `migrations/versions/`（新增建表迁移脚本）
