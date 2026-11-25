# Proposal: 业务开发者可以用 `model="auto"` 并声明数据合规等级，从而让机密数据只被路由到满足合规的模型

## Why

作为**业务开发者**，我希望在调用 `POST /v1/chat/completions` 时传入 `model="auto"`（或预定义的虚拟策略组名）并通过 `X-Maas-Compliance` 声明数据敏感等级，使网关在热路径中自动执行合规、健康、权限、能力与上下文窗口硬过滤并选出可用模型，从而确保 `L3_CONFIDENTIAL` 等机密数据绝对不会流出到 `L1_PUBLIC` 外部云端模型，同时在响应头中清晰返回路由决策依据（`X-Maas-Route-Reason`）。

Phase 1（1.1–1.11）已实现显式 `model_id` 代理、模型注册表只读快照与健康探测熔断，但尚无 `model-router` 模块：`model="auto"` 目前被视为未注册模型返回 404，也未对 `X-Maas-Compliance` / `X-Maas-SLA` / `X-Maas-Scene` 做统一路由上下文解析与合规硬过滤。本 Change 落地 **PRD `RTR-01`、`RTR-02`、`RTR-03`（硬过滤阶段）、`RTR-04`**，是 **Phase 2：智能路由、计费与基础观测** 的首个 Change（路线图编号 2.1）。

## What Changes

- **新建 `model-router` 模块（`src/maas_gateway/modules/router/`）**：
  - 路由上下文解析（`RTR-02`）：从请求头解析 `X-Maas-Scene`（`chat | coding | rag | summarization | extraction`）、`X-Maas-SLA`（`low_latency | balanced | high_quality | low_cost`）、`X-Maas-Compliance`（`L1_PUBLIC | L2_INTERNAL | L3_CONFIDENTIAL`），非法值返回 HTTP 400。
  - 双路由模式（`RTR-01`）：
    1. **显式指定模式**：`model` 为具体注册 `model_id`，保持既有 404/403/503 校验，新增合规等级检查（若目标模型 `compliance_level < 请求合规要求`，返回 HTTP 403 `compliance_violation`）。
    2. **智能策略模式**：`model="auto"` 或已配置的虚拟策略组名（如 `"smart-chat"`、`"coding"`），从 `RegistryService` 进程内只读快照执行全量硬过滤（零 DB IO）。
  - 五维硬过滤（`RTR-03` 硬过滤）：按 `health_status == active`、虚拟 Key `allowed_models` 权限、数据合规等级（`required_compliance <= model.compliance_level <= key.max_compliance_level`）、所需能力（`streaming` / `tool_calling` / `json_schema`）及 `context_window >= estimated_input_tokens` 筛选候选模型；无可用候选时返回 HTTP 503 `no_available_model`。
  - 结构化 `route_reason`（`RTR-04`）：生成包含 `strategy`、`scene`、`sla`、`compliance`、`candidates`、`filtered_out`、`selected`、`fallback_chain` 的 JSON 摘要写入 `X-Maas-Route-Reason`。
  - 预留可插拔 `CandidateScorer` 协议接口，供 `2.2 add-sla-weighted-scoring` 无缝接入加权打分，本 Change 默认提供确定性基线排序（`quality_tier DESC, baseline_ttft_ms ASC, model_id ASC`）。
- **接入 `ChatPipeline` 与 `/v1/chat/completions`**：
  - `api/v1/chat.py` 解析 `X-Maas-Scene`、`X-Maas-SLA`、`X-Maas-Compliance` 并构造 `RouteIntent` 传入 `ChatPipeline`。
  - `ChatPipeline` 委托 `RouterService.route(...)` 完成选型与 `route_reason` 生成，流式与非流式路径统一复用。

## Capabilities

### New Capabilities

- `model-router`: 提供显式/智能策略双模式路由、路由意图头解析、合规/健康/权限/能力/上下文窗口硬过滤以及结构化 `X-Maas-Route-Reason` 生成能力。

### Modified Capabilities

- 无（现有 `api-gateway`、`model-registry`、`prompt-tool-adapter` 对外契约保持向后兼容）。

## Out of Scope

- **SLA 与场景多维加权打分**：归属 `2.2 add-sla-weighted-scoring`（复用本 Change 定义的 `CandidateScorer` 协议）。
- **上游故障自动 Fallback 重试切换**：归属 `2.3 add-upstream-fallback`（复用本 Change 输出的有序 `fallback_chain`）。
- **控制面动态路由策略 CRUD（`GET/PUT /admin/v1/policies/routing`）**：待 `2.2`/`2.3` 策略结构稳定后统一暴露，本 Change 先通过 `Settings` 支持静态虚拟策略组配置。

## Impact

- **对外 API 变更**：
  - `POST /v1/chat/completions` 新增支持 `model="auto"` 及配置的虚拟策略组名；支持并校验 `X-Maas-Scene`、`X-Maas-SLA`、`X-Maas-Compliance` 请求头；响应头 `X-Maas-Route-Reason` 升级为完整结构化 JSON（显式模式保留 `"strategy":"explicit"` 与 `"selected"` 字段兼容 Phase 1 测试）。
  - 新增错误码：HTTP 400 `invalid_route_header`、HTTP 403 `compliance_violation`、HTTP 503 `no_available_model`。
- **数据库 Schema 变更**：**无**（零新增表、零 Alembic 迁移）。
- **新增第三方依赖**：**无**。
- **性能影响**：硬过滤与选型纯内存遍历 `RegistryService` 只读快照，耗时 < 0.2 ms，对 `gateway_overhead_ms` 无显著开销。
