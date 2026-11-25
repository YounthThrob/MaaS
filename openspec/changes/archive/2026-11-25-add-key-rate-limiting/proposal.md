# Proposal: 平台管理员可以为虚拟 Key 设置 RPM/TPM 上限，从而防止单一调用方耗尽共享推理资源

## Why

在多租户共享私有 GPU 推理节点（如单卡 RTX 4090 上的 vLLM）与外部云模型 API 的场景下，若缺乏请求速率与 Token 消耗速率限制，单一业务调用方的突发流量或异常循环会迅速占满推理队列与显存带宽，导致其他租户请求大面积超时甚至服务雪崩。

本 Change 面向**平台管理员**，在数据面强制执行虚拟 Key 上配置的 **RPM（每分钟请求数）** 与 **TPM（每分钟 Token 数）** 上限，从而有效防止单一调用方耗尽共享推理资源，保障多租户隔离与服务稳定性。

- **关联 PRD 需求**：`GW-04`
- **所属阶段**：`Phase 1`（路线图编号 `1.8`，依赖 `1.6 add-chat-completions-proxy`）

## What Changes

- 在 `api-gateway` 模块中引入可插拔的 `RateLimiter` 协议及进程内异步滑动窗口（60 秒窗口）实现，按虚拟 Key 维度独立追踪 RPM 与 TPM 消耗。
- 在对话请求管道（`POST /v1/chat/completions`）的鉴权之后、调用上游之前接入限流预检：校验当前虚拟 Key 的 RPM 与预估 TPM，超限时立即阻断并返回 HTTP `429 Too Many Requests`、标准 `Retry-After` 响应头与 OpenAI 格式错误体，不触发上游推理调用。
- 在对话请求完成后（含非流式与流式响应）按上游返回的实际 `usage.total_tokens` 对 TPM 窗口进行精确记账与预占修正；若响应缺失 `usage`，回退为启发式估算值记账。
- 新增 `RateLimitExceededError`（HTTP 429，OpenAI 错误类型 `rate_limit_error`，错误码 `rate_limit_exceeded`）并在全局异常处理器中透传 `Retry-After` 响应头，同时记录结构化限流日志。

## Capabilities

### New Capabilities

- `api-gateway`: 为虚拟 Key 提供基于 60 秒滑动窗口的 RPM/TPM 限流检查、实际用量记账与超限 HTTP 429 拦截能力（GW-04）。

### Modified Capabilities

<!-- openspec/specs/ 当前为空，无存量 Spec 修改。 -->

## Out of Scope

- **分布式 Redis 限流后端**：本 Change 仅交付 `RateLimiter` 协议与进程内滑动窗口实现；多实例部署下的 Redis Lua 原子限流后端留待 Phase 3 `3.6 add-redis-rate-limiter`。
- **租户/成本中心预算控制与 HTTP 402 阻断**：属于 `GW-05` 与 `BIL-03`，留待 Phase 2 `2.5 add-budget-hard-limit`。
- **Prometheus `/metrics` 指标端点暴露**：属于 `OBS-04`，留待 Phase 2 `2.9 add-prometheus-metrics`；本 Change 仅记录结构化限流事件日志并预留监控钩子。
- **虚拟 Key 签发、吊销与权限管理**：`virtual_keys` 表及 `rpm_limit`/`tpm_limit` 的创建与存储已由 `1.4 add-virtual-key-issuance` 完成，本 Change 不重复实现，也不新增 Admin 管理端点。
- **非推理端点限流**：`GET /v1/models`、`GET /health` 与 `/admin/v1/*` 不消耗 GPU 推理算力，不纳入本 Change 的 RPM/TPM 限流范围。
- **PRD §1.3 非目标**：不包含在线充值/支付、前端管理台 UI、底层推理引擎改造或 K8s 弹性调度。

## Impact

- **对外 API 变更**：
  - `POST /v1/chat/completions`：当虚拟 Key 触发 RPM 或 TPM 限流时，返回 HTTP `429 Too Many Requests`，响应头携带标准 `Retry-After`（正整数秒）与 `X-Maas-Trace-Id`，响应体遵循 OpenAI 错误格式（`type: "rate_limit_error"`, `code: "rate_limit_exceeded"`）。
  - 正常响应体字段语义与路径不变，不引入破坏性变更。
- **数据库 Schema 变更**：无。复用 `1.4 add-virtual-key-issuance` 已创建的 `virtual_keys.rpm_limit` 与 `virtual_keys.tpm_limit` 字段，无需新增 Alembic 迁移。
- **新增第三方依赖**：无。进程内滑动窗口限流器仅使用 Python 标准库（`collections`、`asyncio`、`math`）。
- **受影响代码与配置**：
  - `src/maas_gateway/core/errors.py`（新增 `RateLimitExceededError` 及 `Retry-After` 头处理）
  - `src/maas_gateway/core/config.py` 与 `.env.example`（新增 `MAAS_RATE_LIMIT_BACKEND`、`MAAS_RATE_LIMIT_WINDOW_SECONDS` 等配置项）
  - `src/maas_gateway/modules/gateway/`（新增 `rate_limiter.py`，扩展 `service.py`）
  - `src/maas_gateway/pipeline/chat.py`（接入限流预检与请求后 TPM 记账）
  - `src/maas_gateway/main.py`（lifespan 中初始化限流器实例并注入依赖）
