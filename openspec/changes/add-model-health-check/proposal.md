# Proposal: 运维人员可以依赖网关周期探测上游健康并自动熔断故障模型，从而避免请求持续打到宕机节点

## Why

作为**运维人员**，我可以依赖网关在后台周期性探测上游推理节点与外部模型 API 的健康状态，并在节点连续故障时自动将其熔断为 `degraded`（故障恢复后自动切回 `active`），同时支持通过控制面手动触发单模型探测，从而在私有 GPU 节点（如 RTX 4090 vLLM）或外部云 API 宕机/超时时及时摘除故障模型，避免业务请求持续打到不可用节点造成大面积超时与重试雪崩。

当前 `1.2 add-model-registry-config-sync` 与 `1.3 add-model-admin-api` 已在 `model_registry` 中持久化 `health_status`（`active` / `degraded` / `disabled`）并支持手工 `PATCH` 切换，但缺乏主动健康探测与自动状态流转机制。本 Change 落地 **PRD `REG-05`** 及 **PRD §5.2** 控制面健康检查端点，属于 **Phase 1：最小闭环网关（MVP）**（路线图编号 1.11，依赖 `1.3 add-model-admin-api`）。

## What Changes

- **后台周期健康探测**：网关启动（`lifespan`）时按配置启动异步后台任务，周期性并发探测所有处于 `active` / `degraded` 状态的纳管模型（探测上游 `{api_base}/models` 或 `/health`），跳过管理员显式禁用的 `disabled` 模型；网关关闭时优雅取消并清理后台任务。
- **自动熔断与自动恢复状态机**：
  - `active` 模型连续探测失败次数达到阈值（默认 `3` 次）时，自动将 `health_status` 切换为 `degraded`，持久化至 `model_registry` 并原子刷新 `RegistryService` 进程内只读快照；中间出现成功探测则重置失败计数。
  - `degraded` 模型继续接受后台周期探测，连续探测成功达到恢复阈值（默认 `1` 次）时，自动将 `health_status` 恢复为 `active`，写库并刷新快照。
  - `disabled` 模型不受后台自动熔断或自动恢复影响；若探测期间模型被管理员禁用或删除，健康检查不覆盖人工决策。
- **控制面手动健康检查接口**：新增 `POST /admin/v1/models/{model_id}/healthcheck`（受 Admin Master Token 鉴权保护），允许运维人员按需立即探测指定模型并返回实时健康状态、延迟与错误摘要（不含明文密钥）。
- **配置项扩展**：在 `Settings` 与 `.env.example` 中新增 `MAAS_HEALTHCHECK_*` 系列配置项（开关、周期、单次超时、失败熔断阈值、恢复阈值、并发上限与探测路径策略）。

## Capabilities

### New Capabilities

- `model-registry`: 为纳管模型提供上游周期健康探测、连续失败自动熔断为 `degraded`、故障恢复自动切回 `active`、`disabled` 状态保护以及控制面手动触发单模型健康检查能力。

### Modified Capabilities

<!-- 无：当前 openspec/specs/ 为空，待归档合并入主规范 -->

## Out of Scope

- **智能路由与自动 Fallback 切换**：不实现 Phase 2 Router 的多维度打分与上游报错自动切换链路（归属 `2.1`–`2.3`，它们直接消费本 Change 维护的 `health_status` 快照）。
- **可观测指标与告警推送**：不新增 Prometheus 指标（归属 `2.9 add-prometheus-metrics`）或飞书/钉钉/Webhook 故障告警通知。
- **多实例分布式选主与跨实例广播**：Phase 1 为单实例 MVP，不实现基于 Redis 的分布式探测选主或 Pub-Sub 快照广播（归属 Phase 3 生产化）。
- **模型注册表 CRUD 与启动配置同步**：已由 `1.2` 与 `1.3` 实现，本 Change 不重复实现或变更其既有接口契约。
- **PRD §1.3 明确的非目标**：不自研底层推理引擎，不提供前端管理后台 UI、在线支付收银台、模型微调平台或 K8s GPU 集群弹性调度器。

## Impact

- **对外 API 变更**：
  - 新增控制面端点 `POST /admin/v1/models/{model_id}/healthcheck`（需 `Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN>`；返回 `200 OK` 探测结果、`401` 鉴权失败、`404` 模型不存在；响应头携带 `X-Maas-Trace-Id`）。
  - 既有 `GET /admin/v1/models`、`GET /admin/v1/models/{model_id}` 及数据面依赖的 `RegistryService` 快照将实时反映自动熔断/恢复后的 `health_status`。
- **数据库 Schema 变更**：**无**。直接复用 `1.2` 建立的 `model_registry.health_status` 与 `updated_at` 字段，不新增数据表或列，无需新增 Alembic 迁移脚本。
- **新增第三方依赖**：**无**。复用已锁定技术栈中的 `httpx.AsyncClient`、标准库 `asyncio` 与 `structlog`。
- **配置与代码影响**：
  - 配置：`src/maas_gateway/core/config.py` 与 `.env.example` 新增 `MAAS_HEALTHCHECK_*` 环境变量。
  - 代码：`src/maas_gateway/modules/registry/`（新增健康检查模块并扩展 `service.py`、`schemas.py`、`repository.py`）、`src/maas_gateway/api/admin/models.py`、`src/maas_gateway/api/deps.py` 与 `src/maas_gateway/main.py`（`lifespan` 启停后台任务与复用 `httpx.AsyncClient`）。
