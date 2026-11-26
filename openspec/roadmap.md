# Change 路线图（PRD → OpenSpec Changes）

> 拆分原则：每个 Change 小而可独立验收，标题采用用户故事格式「**<角色>可以<完成某个目标>，从而<获得某种结果>**」。
> Change ID 为 kebab-case 动词开头（AGENTS.md §2）。按顺序实施，后一个 Change 可依赖前面已完成的 Change。
> Phase 1（1.1–1.11）与 Phase 2（2.1–2.10）已全部实现并归档；Phase 3（3.1–3.8）已创建完整 OpenSpec 工件，准备按顺序 `/opsx-apply` 实施。

## Phase 1：最小闭环网关（MVP，已完成归档）

| # | Change ID | 用户故事 | PRD | Capability | 依赖 |
| :-- | :-- | :-- | :-- | :-- | :-- |
| 1.1 | `add-gateway-bootstrap` | 运维人员可以启动网关并通过 `/health` 确认其存活，从而为后续能力提供可运行、可追踪的基础服务 | OBS-01, §5.1 `/health`, AGENTS §5.5 | api-gateway, observability-tracing | — |
| 1.2 | `add-model-registry-config-sync` | 平台管理员可以在 `config/models.yaml` 中声明纳管模型，从而在网关启动时自动完成模型注册 | REG-01~04, REG-06 | model-registry | 1.1 |
| 1.3 | `add-model-admin-api` | 平台管理员可以通过 Admin API 增删改查模型，从而无需重启即可热更新模型配置 | REG-06, §5.2 | model-registry | 1.2 |
| 1.4 | `add-virtual-key-issuance` | 平台管理员可以为租户及成本中心签发和吊销虚拟 Key，从而让各业务方获得相互隔离、受控的访问凭证 | GW-01, GW-02, GW-03 | api-gateway | 1.1 |
| 1.5 | `add-virtual-key-model-listing` | 业务开发者可以用虚拟 Key 调用 `GET /v1/models`，从而只看到自己有权使用且可用的模型 | GW-02, GW-03, REG 场景 1 | api-gateway, model-registry | 1.2, 1.4 |
| 1.6 | `add-chat-completions-proxy` | 业务开发者可以用虚拟 Key 以 OpenAI 格式调用指定模型完成非流式对话，从而零改造接入私有 vLLM 模型 | ADP-01, GW-03 场景, §5.1 返回头 | prompt-tool-adapter, api-gateway | 1.5 |
| 1.7 | `add-sse-streaming-proxy` | 业务开发者可以以 SSE 流式方式获取对话结果，从而在首个 Token 生成时即可展示给终端用户 | ADP-06, NFR 流式稳定性 | prompt-tool-adapter | 1.6 |
| 1.8 | `add-key-rate-limiting` | 平台管理员可以为虚拟 Key 设置 RPM/TPM 上限，从而防止单一调用方耗尽共享推理资源 | GW-04 | api-gateway | 1.6 |
| 1.9 | `add-prompt-tool-adaptation` | 业务开发者可以使用 `developer` 角色与 `tools` 调用 Qwen 模型，从而获得标准 OpenAI 格式的 `tool_calls` | ADP-01(Qwen), ADP-02, ADP-03 | prompt-tool-adapter | 1.6 |
| 1.10 | `add-structured-output-adaptation` | 业务开发者可以通过 `response_format` 请求 JSON Schema 结构化输出，从而直接获得可解析的结构化结果 | ADP-04 | prompt-tool-adapter | 1.6 |
| 1.11 | `add-model-health-check` | 运维人员可以依赖网关周期探测上游健康并自动熔断故障模型，从而避免请求持续打到宕机节点 | REG-05 | model-registry | 1.3 |

**Phase 1 DoD**：虚拟 Key 经网关调用 RTX 4090 `qwen-14b`（含流式、Tool Call、JSON Schema）成功；越权与超限流正确拦截；单元 + 集成测试全绿。

## Phase 2：智能路由、计费与基础观测（已完成归档）

| # | Change ID | 用户故事 | PRD | Capability | 依赖 |
| :-- | :-- | :-- | :-- | :-- | :-- |
| 2.1 | `add-compliance-aware-routing` | 业务开发者可以用 `model="auto"` 并声明数据合规等级，从而让机密数据只被路由到满足合规的模型 | RTR-01, RTR-02, RTR-03(硬过滤), RTR-04 | model-router | 1.5, 1.6, 1.11 |
| 2.2 | `add-sla-weighted-scoring` | 业务开发者可以通过 `X-Maas-SLA` / `X-Maas-Scene` 声明偏好，从而在成本、延迟、质量间自动获得最优模型 | RTR-03(打分), §5.2 `/policies/routing` | model-router | 2.1 |
| 2.3 | `add-upstream-fallback` | 业务开发者可以在首选模型超时或报错时仍拿到结果，从而不感知单个上游的故障 | RTR-03(Fallback) | model-router | 2.2 |
| 2.4 | `add-usage-ledger-metering` | 财务管理员可以获得每次请求的 Token 计量流水，从而按租户和成本中心精确核算成本 | BIL-01, BIL-02 | billing-metering | 1.6, 1.7 |
| 2.5 | `add-budget-hard-limit` | 成本中心负责人可以设置预算硬上限，从而在超支时自动阻断后续请求 | BIL-03(硬阈值), GW-05 | billing-metering, api-gateway | 2.4 |
| 2.6 | `add-budget-alert-webhook` | 成本中心负责人可以在预算达到软阈值时收到告警，从而提前干预避免超支 | BIL-03(软阈值) | billing-metering | 2.4, 2.5 |
| 2.7 | `add-billing-query-export` | 财务管理员可以按维度查询并导出账单，从而完成内部结算 | BIL-04, §5.2 `/billing/*` | billing-metering | 2.4 |
| 2.8 | `add-request-trace-recording` | 运维人员可以按 `trace_id` 查询请求全链路详情，从而快速定位慢请求和故障 | OBS-02, OBS-03, §5.2 `/traces` | observability-tracing | 2.1, 2.3 |
| 2.9 | `add-prometheus-metrics` | 运维人员可以通过 `/metrics` 采集网关指标，从而在 Grafana 中监控 SLA | OBS-04, §5.1 `/metrics` | observability-tracing | 2.8 |
| 2.10 | `add-reasoning-content-normalization` | 业务开发者可以调用推理模型而只拿到干净的 `content`，从而无需自行处理思考标签 | ADP-05 | prompt-tool-adapter | 1.6, 1.7 |

**Phase 2 DoD**：配置 2 个以上模型验证按合规/SLA 自动选型与故障 Fallback；验证 Token 落账、预算超额 `402` 与 Webhook 告警；`/metrics`、Trace 查询与推理模型 `<think>` 标准化均通过单元与集成测试。

## Phase 3：企业安全护栏与生产加固（已创建完整工件）

| # | Change ID | 用户故事 | PRD | Capability | 依赖 |
| :-- | :-- | :-- | :-- | :-- | :-- |
| 3.1 | `add-pii-redaction` | 租户管理员可以开启 PII 脱敏策略，从而确保敏感信息不以明文流出到上游或日志 | SAF-01, SAF-02, §5.2 `/tenants/{id}/safety-policy` | safety-guardrails, api-gateway | 1.4, 2.8 |
| 3.2 | `add-prompt-injection-guard` | 租户管理员可以开启提示注入拦截，从而防止系统提示被套取或指令被覆盖 | SAF-03 | safety-guardrails | 3.1 |
| 3.3 | `add-content-moderation` | 租户管理员可以启用内容安全审核，从而阻止违法违规内容进出模型 | SAF-04 | safety-guardrails | 3.1 |
| 3.4 | `add-tiered-refusal-policy` | 租户管理员可以为安全事件配置 block / redact / audit_only 策略，从而在安全与可用性间取得平衡 | SAF-05 | safety-guardrails | 3.1, 3.2, 3.3 |
| 3.5 | `add-trace-exporters` | 运维人员可以把 Trace 导出到 OpenTelemetry / Langfuse，从而接入既有观测平台 | OBS-05 | observability-tracing | 2.8 |
| 3.6 | `add-redis-rate-limiter` | 运维人员可以在多实例部署下使用 Redis 共享限流状态，从而保证限流全局准确 | GW-04(生产) | api-gateway | 1.8 |
| 3.7 | `add-production-deployment` | 运维人员可以通过 Docker Compose 一键部署 PostgreSQL + Redis + 网关，从而快速上线生产环境 | NFR 部署弹性 | api-gateway | 3.6 |
| 3.8 | `add-gateway-overhead-benchmark` | 运维人员可以运行压测脚本验证网关附加开销，从而确认 P99 < 30 ms | NFR 网关附加延迟 | observability-tracing | 3.4, 3.6 |

**Phase 3 DoD**：模拟 PII 与提示注入/违规内容全部按策略拦截或脱敏且日志/Trace 无明文泄露；OTLP/Langfuse 异步导出故障隔离；Redis 多实例共享限流通过测试；Docker Compose + PostgreSQL 生产部署资产完整；并发压测 `gateway_overhead_ms` P99 < 30 ms。

---

## Phase 1 跨 Change 共享设计约定

> 各 Change 的 `design.md` MUST 与以下约定保持一致，避免并行编写时接口冲突。

1. **应用骨架（1.1 建立）**：`main.create_app()` + lifespan；`core/config.py` `Settings`（`MAAS_` 前缀）；`core/errors.py` `MaasError` 层级 + 全局处理器输出 OpenAI 错误格式；`core/logging.py` structlog；`core/clock.py` 可注入时钟；`core/db.py` 异步 engine / session 工厂；Alembic 初始化于 `migrations/`。
2. **Trace ID（1.1 建立）**：中间件为每个请求生成或沿用 `traceparent` / `X-Request-Id` 中的 ID，统一为 32 位十六进制 `trace_id`，绑定到 structlog contextvars，并写入所有响应的 `X-Maas-Trace-Id`（含错误响应）。
3. **注册表（1.2 建立）**：表 `model_registry`；`RegistryService` 维护进程内只读快照（`get_model(model_id)` / `list_models()`），写操作后刷新快照，热路径不查库；`api_key_ref` 由 `core/security.resolve_secret_ref()` 在调用上游时解析。
4. **Admin 鉴权（1.3 建立）**：`api/deps.py` 中 `require_admin`，校验 `Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN>`（`hmac.compare_digest`），失败 401。
5. **租户与 Key（1.4 建立）**：表 `tenants` / `cost_centers` / `virtual_keys`；Key 生成、加盐哈希、前缀脱敏位于 `core/security.py`；`GatewayService` 提供签发、吊销、按哈希查 Key。
6. **数据面鉴权（1.5 建立）**：`api/deps.py` 中 `authenticate_virtual_key` 返回 `AuthContext(tenant_id, cost_center_id, key_id, allowed_models, max_compliance_level, rpm_limit, tpm_limit)`；Key 信息进程内 TTL 缓存，吊销时失效。缺失/无效/吊销/过期 Key → 401 `invalid_api_key`。
7. **对话管道（1.6 建立）**：`pipeline/chat.py` 编排 鉴权上下文 → 模型解析与授权（未注册 404 `model_not_found`，未授权 403 `model_not_allowed`，`disabled` 不可用）→ Adapter → 上游。Phase 1 仅支持显式 `model_id`（`auto` 等策略组由 Phase 2 Router 提供，Phase 1 视为未注册模型）。Adapter 协议 `ChatAdapter`（`modules/adapters/base.py`），按 `provider` 经注册表选择实现；上游 httpx `AsyncClient` 在 lifespan 中创建。上游 5xx/连接错误 → 502 `upstream_error`，超时 → 504 `upstream_timeout`。成功响应携带 `X-Maas-Model-Used`、`X-Maas-Route-Reason`（显式模式：`{"strategy":"explicit",...}`）、`X-Maas-Fallback-Used: false`。
8. **流式（1.7）**：在 1.6 管道上增加 `stream=true` 分支，逐块透传，注入 `stream_options.include_usage`，客户端断开时 `aclose()` 上游。
9. **限流（1.8）**：`RateLimiter` 协议 + 进程内滑动窗口实现（Redis 实现留给 3.6）；在鉴权后、调用上游前检查 RPM 与预估 TPM，请求完成后按实际 usage 记账。
10. **Adapter 扩展（1.9 / 1.10）**：只在 `modules/adapters/` 内扩展，不改动管道对外行为；能力不支持时返回 400 `invalid_request_error`（code 分别为 `tools_not_supported` / `response_format_not_supported`）。
11. **健康检查（1.11）**：lifespan 启动后台任务周期探测；状态变化写库并刷新注册表快照。

---

## Phase 2 跨 Change 共享设计约定

> 各 Change 的 `design.md` MUST 与以下约定保持一致，避免接口冲突。

1. **智能路由（2.1–2.3）**：`modules/router/` 仅依赖 `RegistryService` 只读快照；`2.1` 定义 `RouteIntent`、`RouteDecision`、`RouteReason` 与 `CandidateScorer` 协议；`2.2` 以 `WeightedCandidateScorer` + `LatencyTracker` 替换默认排序器并暴露 `/admin/v1/policies/routing`；`2.3` 在 `ChatPipeline` 中遍历 `RouteDecision.candidates` 执行同合规等级 Fallback（流式仅建连前切换）。
2. **计费与预算（2.4–2.7）**：金额一律 `Decimal`（DB `Numeric(18, 8)`，默认 `CNY`）；主键前缀 `led_`（`usage_ledger`）与 `alt_`（`budget_alerts`）；迁移序号依次为 `0003`（`usage_ledger`）、`0004`（`virtual_keys` 预算列）、`0005`（`budget_alerts`）；落账与 Webhook 告警均走 `BillingService` 异步旁路队列，异常绝不影响主请求。
3. **可观测性（2.8–2.9）**：迁移 `0006` 创建 `request_traces`（默认不落盘明文 Prompt/Completion 正文）；`ObservabilityService` 异步旁路落盘并预留 `TraceExporter` 协议；`MaasMetrics` 使用独立 `CollectorRegistry` 暴露 PRD `OBS-04` 6 个低基数指标至 `GET /metrics`。
4. **推理内容标准化（2.10）**：只在 `modules/adapters/` 内通过 `MAAS_ADAPTER_REASONING_MODE`（`separate | strip | passthrough`）扩展，不破坏既有 OpenAI 兼容契约。

---

## Phase 3 跨 Change 共享设计约定

> 各 Change 的 `design.md` MUST 与以下约定保持一致，避免并行编写时接口冲突。

1. **安全护栏（3.1–3.4）**：统一收敛在 `modules/safety/`；策略持久化于 `tenants.safety_policy` JSON 字段（无需新增迁移）并经 `AuthContext` 随 Key 缓存加载；`SafetyChecker` Protocol 支持 Pre-call 与 Post-call；所有安全事件（`SafetyEvent`）严禁记录明文 PII 或原始违规词，统一上报至 `ObservabilityService`（`request_traces.safety_events` 与 `maas_safety_blocks_total{tenant, rule_type}`）；`refusal_mode` 默认 `"strict"`（HTTP `400` `safety_policy_violation`），可按租户切换 `"chat_compatible"`（HTTP `200` `finish_reason="content_filter"`）。
2. **外部 Trace 导出（3.5）**：在 `modules/observability/exporters.py` 复用全局 `httpx.AsyncClient` 直接调用 OTLP/HTTP JSON 与 Langfuse Ingestion API，零新增第三方 SDK 依赖，异常在后台协程完全隔离。
3. **分布式限流与生产部署（3.6–3.7）**：`core/redis.py` 管理异步 Redis 客户端；`Settings.rate_limit_backend` 支持 `auto | memory | redis`（默认 `auto`，`MAAS_REDIS_URL` 为空自动降级内存）；`core/db.py` 按方言启用 PostgreSQL 连接池而不破坏 SQLite；新增 `GET /health/ready` 与 `Dockerfile` / `docker-compose.yml` / `scripts/start.{sh,ps1}`。
4. **性能门禁（3.8）**：`scripts/benchmark_overhead.py` 以纯异步方式对完整热路径执行零延迟上游并发压测，输出非流式与 SSE 流式 P50/P95/P99，并以 `P99 < 30 ms` 作为退出码门禁。
