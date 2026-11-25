# Design: add-upstream-fallback

## Context

本设计实现路线图 **2.3 `add-upstream-fallback`**（依赖 `2.1`、`2.2`）。

## Goals / Non-Goals

- **Goals**: 在不破坏合规边界与流式零缓冲的前提下，为非流式和流式（建连阶段）请求提供最多 `max_fallback_retries` 次自动 Fallback，并产出结构化 `FallbackAttempt` 记录供 `2.8` Trace 消费。
- **Non-Goals**: 不在流式首帧发出后做跨模型续写；不对上游 `400`/`422` 做无意义重试。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `src/maas_gateway/core/config.py` & `.env.example` | 新增 `router_max_fallback_retries: int = 2`（`ge=0, le=5`）与 `router_explicit_fallback_enabled: bool = False`。 |
| `src/maas_gateway/modules/router/schemas.py` | 新增 `FallbackAttempt(model_id, error_code, status_code, latency_ms)` 不可变模型；`RouteDecision` 携带完整有序 `candidates: tuple[ModelRecord, ...]`。 |
| `src/maas_gateway/modules/router/service.py` | 当 `explicit_fallback_enabled=True` 且显式指定模型时，按同等合规等级与能力硬过滤补充备选候选链；否则显式模式仅含目标模型本身。 |
| `src/maas_gateway/pipeline/chat.py` | 在 `complete()` 与 `stream_complete()`（建连阶段）封装候选遍历循环：按当前候选重新解析 `adapter` + `api_key` + `build_request()`；捕获可重试上游故障（5xx / 429 / Timeout / HTTPError）并记录 `FallbackAttempt` 后切换下一候选；全部失败则抛出最后一次上游错误。 |

## Decisions

### 决策 1：同合规等级保障
- 所有 Fallback 候选均来自 `RouteDecision.candidates`（已通过 `2.1` 五维硬过滤），天然保证 `model.compliance_level >= required_compliance`，杜绝 Fallback 导致机密数据降级泄露至公有云。

### 决策 2：每次切换重新走 Adapter
- 不同候选模型可能属于不同 Provider（如 vLLM Qwen → DeepSeek），因此每次 Fallback 切换 MUST 重新调用 `adapters.resolve_adapter(candidate)`、`resolve_upstream_api_key(candidate)` 与 `adapter.build_request(...)`。
