# Proposal: 业务开发者可以在首选模型超时或报错时仍拿到结果，从而不感知单个上游的故障

## Why

作为**业务开发者**，我希望当 Router 选中的首选模型返回上游 `5xx`、连接错误、超时或上游 `429` 时，网关自动按有序候选链切换到下一个满足**同等合规等级**的模型并重试，从而让业务方对单点上游故障无感知，同时通过 `X-Maas-Fallback-Used: true` 与 `X-Maas-Model-Used` 透明告知实际执行模型。

`2.1` 与 `2.2` 已建立合规硬过滤与加权排序并输出有序 `fallback_chain`，但 `ChatPipeline` 目前仅尝试首个模型。本 Change 落地 **PRD `RTR-03`（自动 Fallback 阶段）**，路线图编号 **2.3**（依赖 `2.2`）。

## What Changes

- **可配置 Fallback 策略**：在 `Settings` 与 `.env.example` 新增 `MAAS_ROUTER_MAX_FALLBACK_RETRIES`（默认 `2`，即最多尝试 `1 + 2 = 3` 个候选模型）与 `MAAS_ROUTER_EXPLICIT_FALLBACK_ENABLED`（默认 `false`，控制显式指定模型是否允许同合规等级 Fallback）。
- **可重试错误判定**：仅对可重试上游故障触发 Fallback：上游 `5xx`（含 500/502/503/504）、上游 `429`、连接错误（`httpx.HTTPError`）与超时（`httpx.TimeoutException`）；对客户端参数错误（上游 `400`/`422`）或鉴权/限流错误不重试直接返回。
- **非流式与流式首包前 Fallback**：
  - 非流式请求：首选失败时按 `fallback_chain` 顺次重建上游请求并切换，严守同等合规等级（仅从已通过合规硬过滤的候选链中选取）。
  - SSE 流式请求：在**上游建立流连接阶段（首包发送给客户端前）**支持自动 Fallback；一旦首帧 SSE 已下发客户端，中断仅通过既有 SSE error frame 通知，不重复拼接输出。
- **响应头与尝试记录**：切换成功时设置 `X-Maas-Fallback-Used: true`、`X-Maas-Model-Used: <最终模型>`，更新 `X-Maas-Route-Reason` 并在 `ChatPipelineResult` / `ChatStreamResult` 中记录结构化 `fallback_attempts`（供 `2.8` Trace 落盘消费）。

## Capabilities

### New Capabilities
- 无。

### Modified Capabilities
- `model-router`: 新增上游故障自动 Fallback 重试链路、可重试错误分类、流式首包前切换与 `fallback_attempts` 结构化记录。

## Out of Scope
- 将 `fallback_attempts` 持久化到 `request_traces` 表（归属 `2.8 add-request-trace-recording`）。
- 依据单次请求失败立即永久修改数据库 `health_status`（健康状态机仍由 `1.11` 负责）。

## Impact
- **对外 API**：Fallback 成功时响应头 `X-Maas-Fallback-Used` 为 `"true"`，`X-Maas-Model-Used` 为最终成功的模型 ID。
- **数据库 Schema**：无。
- **新增依赖**：无。
