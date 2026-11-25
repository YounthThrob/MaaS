# Proposal: 平台管理员可以通过 Admin API 增删改查模型，从而无需重启即可热更新模型配置

- **Change ID**: `add-model-admin-api`
- **路线图编号**: 1.3（Phase 1：最小闭环网关 MVP）
- **关联 PRD 需求**: `REG-06`、PRD §5.2（控制面 API — Model Registry）、AGENTS.md §5.4 / §5.5 / §7
- **前置依赖**: `add-model-registry-config-sync`（1.2，已建立 `model_registry` 表与 `RegistryService` 内存快照）

## Why

当前模型注册表仅支持网关启动时从 `config/models.yaml` 同步（Change 1.2）。在实际企业级 MaaS 运营中，**平台管理员**经常需要动态接入新部署的私有 GPU 模型（如 RTX 4090 上的 vLLM 节点）或云模型、调整计费单价、修改能力标签或紧急下线（`disabled`）异常模型。如果每次变更都必须修改配置文件并重启网关，会导致在线业务流式连接中断且运维成本高。

通过提供受 Admin Master Token 保护的 `/admin/v1/models` 增删改查（CRUD）控制面 API，并在写入持久化存储后立即原子刷新进程内只读快照，**平台管理员**可以安全地在线维护纳管模型，实现**零重启热更新**，同时为后续 1.4+ 的控制面接口建立统一的 Admin 鉴权机制。

## What Changes

1. **建立控制面 Admin Master Token 鉴权依赖**
   - 在 `api/deps.py` 中新增 `require_admin` 鉴权依赖，使用常量时间比较（`hmac.compare_digest`）校验 `Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN>`；鉴权失败返回 OpenAI 标准格式的 `401 Unauthorized`。
   - 该鉴权机制与数据面虚拟 Key 体系完全隔离，并供后续所有 `/admin/v1/*` 端点复用。

2. **新增模型管理控制面 CRUD API（`/admin/v1/models`）**
   - `POST /admin/v1/models`：注册新模型（校验元数据、价格、合规等级、能力标签与 `model_id` 唯一性），持久化后立即刷新内存快照，返回 `201 Created`。
   - `GET /admin/v1/models`：分页查询已注册模型列表（支持 `limit` + `cursor` 分页及 `status` / `provider` / `deployment_type` / `compliance_level` 过滤），返回 `200 OK`。
   - `GET /admin/v1/models/{model_id}`：查询单个模型完整元数据，不存在返回 `404 Not Found`。
   - `PATCH /admin/v1/models/{model_id}`：部分更新模型元数据（如调价、切换 `health_status`、修改能力标签或 `api_base` / `api_key_ref`），持久化后立即刷新内存快照，返回 `200 OK`。
   - `DELETE /admin/v1/models/{model_id}`：删除指定模型并立即刷新内存快照，返回 `204 No Content`。

3. **热更新与快照一致性保障**
   - 所有模型写操作（创建、更新、删除）在数据库事务提交后立即刷新 `RegistryService` 进程内只读快照；若校验失败或数据库异常回滚，快照保持原状不变。
   - 所有响应与日志仅暴露 `api_key_ref`（环境变量名引用），严禁解析或返回上游真实密钥，亦严禁在日志/异常中输出 Admin Master Token。

## Capabilities

### New Capabilities
- `model-registry`: 补充模型注册表的控制面在线管理能力，包括 Admin Master Token 鉴权、`/admin/v1/models` 完整 CRUD 与游标分页查询，以及写后立即刷新内存快照的热更新行为（REG-06、§5.2）。

### Modified Capabilities
<!-- 当前 openspec/specs/ 尚无已归档基线规范，本 Change 全部作为 ADDED Requirements 写入 specs/model-registry/spec.md -->

## Out of Scope

本 Change 严格限定在模型控制面 CRUD 与热更新，以下内容不在本次范围内：
- **手动触发健康检查端点与后台周期探测**：`POST /admin/v1/models/{model_id}/healthcheck` 与自动熔断逻辑属于 `add-model-health-check`（1.11，REG-05）。
- **数据面模型列表接口**：`GET /v1/models` 与虚拟 Key 权限过滤属于 `add-virtual-key-model-listing`（1.5）。
- **租户、成本中心与虚拟 Key 管理 API**：`/admin/v1/tenants`、`/admin/v1/cost-centers`、`/admin/v1/keys` 属于 `add-virtual-key-issuance`（1.4）。
- **YAML 配置文件回写**：Admin API 的写操作以数据库为事实来源并刷新内存快照，不反向修改本地 `config/models.yaml` 文件。
- **多实例分布式广播同步**：多实例场景下的跨节点快照通知/Redis Pub-Sub 刷新留待 Phase 3 生产化阶段处理；Phase 1 保障单实例进程内强一致热更新。
- **前端管理后台 UI、模型微调/调度及在线支付**：遵循 PRD §1.3 非目标。

## Impact

- **对外 API 变更（新增）**：
  - `POST /admin/v1/models`
  - `GET /admin/v1/models`（支持 `limit`、`cursor` 及过滤参数）
  - `GET /admin/v1/models/{model_id}`
  - `PATCH /admin/v1/models/{model_id}`
  - `DELETE /admin/v1/models/{model_id}`
  - 所有端点均要求 `Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN>` 并遵循 OpenAI 错误响应格式与 `X-Maas-Trace-Id` 响应头约定。
- **数据库 Schema 变更**：无新增表或字段，直接复用 Change 1.2 建立的 `model_registry` 表；无需新增 Alembic 迁移脚本。
- **新增第三方依赖**：无。全部基于现有锁定技术栈（FastAPI、pydantic v2、SQLAlchemy 2.0 async、structlog）实现。
- **受影响代码模块**：`src/maas_gateway/api/deps.py`、`src/maas_gateway/api/admin/models.py`、`src/maas_gateway/main.py`、`src/maas_gateway/modules/registry/{schemas,repository,service}.py`、`src/maas_gateway/core/errors.py`（如补充冲突/鉴权错误码）。
