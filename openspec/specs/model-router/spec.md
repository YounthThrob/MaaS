# model-router Specification

## Purpose
为 MaaS Gateway 提供合规感知的智能模型路由能力（RTR-01、RTR-02、RTR-03 硬过滤、RTR-04），支持显式模型与 `auto`/策略组模式、路由意图头校验、五维硬过滤与结构化 `X-Maas-Route-Reason` 决策输出。

## Requirements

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

### Requirement: SLA 与场景多维加权打分排序 (RTR-03 打分)

Router MUST 使用 `WeightedCandidateScorer` 对通过硬过滤的候选模型计算 `cost_score`、`latency_score`（优先采用近期实际 TTFT，缺省使用 `baseline_ttft_ms`）与 `quality_score`，按 `X-Maas-SLA` 权重矩阵综合排序，并将最高分模型的得分写入 `X-Maas-Route-Reason` 的 `score` 字段。

#### Scenario: low_cost SLA 优先选择综合单价更低的合规模型
- **GIVEN** Registry 中有两个均满足合规且 `active` 的模型：`cheap-model`（单价低、`quality_tier=3`）与 `expensive-model`（单价高、`quality_tier=5`）
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-SLA: low_cost`
- **THEN** Router 选中 `cheap-model`，且 `X-Maas-Route-Reason` 中 `sla="low_cost"` 且包含有效数值 `score`

#### Scenario: high_quality SLA 优先选择高质量模型
- **GIVEN** Registry 中有两个均满足合规且 `active` 的模型：`cheap-model`（`quality_tier=3`）与 `flagship-model`（`quality_tier=5`）
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-SLA: high_quality`
- **THEN** Router 选中 `flagship-model`

#### Scenario: 近期实际 TTFT 恶化时 low_latency SLA 动态降低该模型排序
- **GIVEN** `model-a`（`baseline_ttft_ms=200`）近期实际 TTFT 飙升至 `3000ms`，而 `model-b`（`baseline_ttft_ms=400`）近期实际 TTFT 为 `350ms`
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-SLA: low_latency`
- **THEN** Router 基于实时 TTFT 统计将 `model-b` 排在首位并选中 `model-b`

### Requirement: 控制面路由策略查询与热更新 (PRD §5.2)

系统 SHALL 提供 `GET /admin/v1/policies/routing` 与 `PUT /admin/v1/policies/routing` 端点（受 Admin Master Token 鉴权保护），允许管理员查询与热更新各 SLA 权重矩阵（各维度权重非负且之和大于 0）及虚拟策略组定义；非法权重配置 MUST 返回 HTTP `400`。

#### Scenario: 管理员通过 PUT 热更新 SLA 权重并立即生效
- **GIVEN** 管理员持有有效 Admin Master Token
- **WHEN** 管理员调用 `PUT /admin/v1/policies/routing` 更新 `balanced` 权重配置，随后调用 `GET /admin/v1/policies/routing`
- **THEN** 两次请求均返回 HTTP `200 OK` 与更新后的权重配置，且后续 `auto` 路由立即按新权重排序

#### Scenario: 提交非法权重配置返回 400
- **GIVEN** 管理员持有有效 Admin Master Token
- **WHEN** 管理员调用 `PUT /admin/v1/policies/routing` 提交负权重或全零权重
- **THEN** 网关返回 HTTP `400 Bad Request`（OpenAI 错误格式）且原配置保持不变

### Requirement: 上游故障自动 Fallback 与同合规等级保障 (RTR-03 Fallback)

当首选候选模型调用发生可重试故障（上游 `5xx`、`429`、超时或连接错误）时，系统 MUST 按 `RouteDecision.candidates` 顺序自动切换至下一个满足同等合规等级的候选模型（最多重试 `MAAS_ROUTER_MAX_FALLBACK_RETRIES` 次，默认 `2` 次）；切换成功时响应头 MUST 设置 `X-Maas-Fallback-Used: true` 与 `X-Maas-Model-Used` 为最终模型，并记录 `fallback_attempts`；若全部候选耗尽则返回最后一次上游错误。

#### Scenario: 首选模型超时自动 Fallback 至次选合规模型
- **GIVEN** 候选列表按排序为 `[model-a, model-b]`（均满足 `L3_CONFIDENTIAL`），且 `model-a` 响应超时、`model-b` 返回 HTTP `200 OK`
- **WHEN** 客户端发起 `model="auto"` 且携带 `X-Maas-Compliance: L3_CONFIDENTIAL`
- **THEN** 系统自动切换至 `model-b` 并返回 HTTP `200 OK`，响应头包含 `X-Maas-Model-Used: model-b`、`X-Maas-Fallback-Used: true`，且 `fallback_attempts` 记录 `model-a` 的超时失败原因

#### Scenario: 上游 400 参数错误不触发 Fallback
- **GIVEN** 候选列表为 `[model-a, model-b]`，且 `model-a` 返回 HTTP `400 Bad Request`
- **WHEN** 客户端发起 `model="auto"` 对话请求
- **THEN** 网关直接返回 HTTP `400`（`upstream_bad_request`），不尝试调用 `model-b`

#### Scenario: 全部候选均失败时返回最后一次上游错误
- **GIVEN** 候选列表为 `[model-a, model-b]`，两者均返回 HTTP `503` 或超时，且重试上限为 `2`
- **WHEN** 客户端发起 `model="auto"` 对话请求
- **THEN** 网关依次尝试 `model-a`、`model-b` 后返回 HTTP `502` 或 `504`（OpenAI 错误格式）

#### Scenario: SSE 流式请求在首包建立前支持自动 Fallback
- **GIVEN** 候选列表为 `[model-a, model-b]`，且 `model-a` 在建连阶段返回 HTTP `503`，`model-b` 正常返回 SSE 流
- **WHEN** 客户端发起 `model="auto"` 且 `stream=true` 的请求
- **THEN** 网关自动切换至 `model-b` 建立流并返回 HTTP `200` SSE 响应，响应头包含 `X-Maas-Model-Used: model-b` 与 `X-Maas-Fallback-Used: true`
