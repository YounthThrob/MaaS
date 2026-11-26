# Spec Delta: model-router

## Purpose

为 MaaS Gateway 提供合规感知的智能模型路由能力（RTR-01、RTR-02、RTR-03 硬过滤、RTR-04），支持显式模型与 `auto`/策略组模式、路由意图头校验、五维硬过滤与结构化 `X-Maas-Route-Reason` 决策输出。

## ADDED Requirements

### Requirement: 路由意图上下文解析与校验 (RTR-02)

系统 SHALL 从请求头解析路由意图上下文：`X-Maas-Scene`（`chat | coding | rag | summarization | extraction`）、`X-Maas-SLA`（`low_latency | balanced | high_quality | low_cost`）与 `X-Maas-Compliance`（`L1_PUBLIC | L2_INTERNAL | L3_CONFIDENTIAL`，缺省为 `L1_PUBLIC`）；当任一请求头包含未定义值时，系统 MUST 拒绝请求并返回 HTTP `400`（OpenAI 错误格式，`type="invalid_request_error"`，`code="invalid_route_header"`），不触发上游推理调用。

#### Scenario: 合法路由意图请求头被正确解析
- **GIVEN** 客户端发送包含 `X-Maas-Scene: coding`、`X-Maas-SLA: low_cost`、`X-Maas-Compliance: L3_CONFIDENTIAL` 的对话请求
- **WHEN** 网关解析路由意图上下文
- **THEN** 系统成功解析 `scene="coding"`、`sla="low_cost"`、`compliance="L3_CONFIDENTIAL"` 并传入 Router 决策

#### Scenario: 非法路由意图请求头返回 400
- **GIVEN** 客户端发送包含 `X-Maas-Compliance: L9_TOP_SECRET` 或 `X-Maas-SLA: ultra_fast` 的对话请求
- **WHEN** 网关解析路由意图上下文
- **THEN** 网关返回 HTTP `400 Bad Request`，响应体符合 OpenAI 错误格式且 `error.code="invalid_route_header"`，响应头包含 `X-Maas-Trace-Id`，不触发上游调用

### Requirement: 双路由模式与显式模式合规校验 (RTR-01)

系统 SHALL 支持两种路由模式：
1. **显式指定模式**：当 `model` 为已注册具体 `model_id` 时，校验模型存在性（404 `model_not_found`）、虚拟 Key 授权（403 `model_not_allowed`）、非禁用状态（503 `model_unavailable`）及合规等级（若模型 `compliance_level` 低于请求 `X-Maas-Compliance`，返回 HTTP `403`，`code="compliance_violation"`）。
2. **智能策略模式**：当 `model="auto"` 或匹配已配置的虚拟策略组名时，由 Router 基于硬过滤从候选模型中自动选型。

#### Scenario: 显式指定低合规模型处理机密数据被 403 拦截
- **GIVEN** 注册表中存在 `cloud-fast-model`（`compliance_level="L1_PUBLIC"`）且虚拟 Key 有权访问该模型
- **WHEN** 客户端显式请求 `model="cloud-fast-model"` 并携带 `X-Maas-Compliance: L3_CONFIDENTIAL`
- **THEN** 网关返回 HTTP `403 Forbidden`，`error.code="compliance_violation"`，不触发上游调用

#### Scenario: 虚拟策略组按配置规则自动选型
- **GIVEN** 网关配置了虚拟策略组 `"coding"`（限定场景 `coding` 与合规要求 `L3_CONFIDENTIAL`）且注册表中存在符合条件的 `qwen-14b-private`
- **WHEN** 客户端发送 `model="coding"` 的对话请求
- **THEN** Router 自动选中 `qwen-14b-private`，响应头 `X-Maas-Model-Used` 为 `"qwen-14b-private"` 且 `X-Maas-Route-Reason` 记录策略组信息

### Requirement: 智能模式五维硬过滤 (RTR-03 硬过滤)

在智能策略模式下，Router MUST 基于 `RegistryService` 进程内只读快照按五个维度硬过滤候选模型：`health_status == active`、虚拟 Key `allowed_models` 授权、合规等级（`required_compliance <= model.compliance_level <= key.max_compliance_level`）、所需能力匹配（`streaming` / `tool_calling` / `json_schema`）及 `context_window >= estimated_input_tokens`；无候选时返回 HTTP `503`（`type="api_error"`，`code="no_available_model"`）。

#### Scenario: 机密数据强制路由至私有部署模型
- **GIVEN** Registry 中有 `qwen-14b-private`（`L3_CONFIDENTIAL`，`active`）与 `cloud-fast-model`（`L1_PUBLIC`，`active`，价格更低、质量分更高）
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-Compliance: L3_CONFIDENTIAL`、`X-Maas-SLA: low_cost`
- **THEN** `cloud-fast-model` 在硬过滤阶段被剔除，Router 选择 `qwen-14b-private`，响应头 `X-Maas-Model-Used` 为 `"qwen-14b-private"`，`X-Maas-Route-Reason` 明确记录 `compliance="L3_CONFIDENTIAL"` 与合规过滤依据

#### Scenario: 工具调用与结构化输出硬过滤掉不支持能力的模型
- **GIVEN** Registry 中有 `plain-model`（`tool_calling=false, json_schema=false`）与 `capable-model`（`tool_calling=true, json_schema=true`）
- **WHEN** 客户端发起 `model="auto"` 且请求体包含 `tools` 或 `response_format={"type":"json_object"}`
- **THEN** `plain-model` 被能力硬过滤剔除，Router 选中 `capable-model`

#### Scenario: 超长输入上下文硬过滤掉小窗口模型
- **GIVEN** Registry 中有 `small-ctx-model`（`context_window=1024`）与 `large-ctx-model`（`context_window=32768`）
- **WHEN** 客户端发起 `model="auto"` 且估算输入 Token 超过 `1024`
- **THEN** `small-ctx-model` 被上下文窗口硬过滤剔除，Router 选中 `large-ctx-model`

#### Scenario: 所有模型被硬过滤剔除时返回 503 no_available_model
- **GIVEN** Registry 中仅存在 `L1_PUBLIC` 模型（或全部 `L3_CONFIDENTIAL` 模型均处于 `degraded`/`disabled`）
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-Compliance: L3_CONFIDENTIAL`
- **THEN** 网关返回 HTTP `503 Service Unavailable`，`error.type="api_error"`、`error.code="no_available_model"`，响应头包含 `X-Maas-Trace-Id`

### Requirement: 结构化路由决策摘要 X-Maas-Route-Reason (RTR-04)

Router MUST 为每次成功路由生成结构化 `route_reason` JSON 并写入响应头 `X-Maas-Route-Reason`（流式与非流式一致），包含 `strategy`、`selected`、`compliance`、`candidates`、`filtered_out`、`fallback_chain`（及已提供的 `scene`/`sla`），同时写入 `X-Maas-Model-Used` 与 `X-Maas-Fallback-Used: false`。

#### Scenario: auto 路由响应携带完整结构化 X-Maas-Route-Reason
- **GIVEN** 客户端使用 `model="auto"` 与 `X-Maas-Compliance: L3_CONFIDENTIAL`、`X-Maas-Scene: coding` 发起对话请求
- **WHEN** 请求成功完成（无论 `stream=false` 或 `stream=true`）
- **THEN** 响应头 `X-Maas-Route-Reason` 为可解析 JSON，包含 `strategy="auto"`、`selected`、`compliance="L3_CONFIDENTIAL"`、`scene="coding"`、`candidates >= 1` 与 `fallback_chain`
