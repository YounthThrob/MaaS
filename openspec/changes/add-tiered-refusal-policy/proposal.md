# Change: 租户管理员可以为安全事件配置 block / redact / audit_only 策略，从而在安全与可用性间取得平衡

## Why
不同业务线对安全拦截的交互体验要求不同：面向 C 端聊天助手的业务希望在触发拦截时返回 HTTP `200` 标准 OpenAI 对话格式的安全拒答文案（避免前端报错弹窗），而面向自动化流水线的严格合规业务希望返回 HTTP `400` 明确拒绝（PRD `SAF-05`）。同时需要统一 `block` / `redact` / `audit_only` 分级策略在非流式与 SSE 流式下的行为、响应头与指标统计。

## What Changes
- 扩展 `SafetyPolicy` 增加分级拒答配置：`refusal_mode`（`strict` → HTTP `400` OpenAI 错误 / `chat_compatible` → HTTP `200` 标准 ChatCompletion 或 SSE 流式拒答模板）、`refusal_message`（可定制统一拒答文案）与全局 `default_action`（`block | redact | audit_only`）。
- 新增 `modules/safety/refusal.py`，构建 OpenAI 兼容的非流式安全拒答响应体与 SSE 流式安全拒答事件序列（含 `finish_reason="content_filter"` 与 `usage` 零计费）。
- 在 `ChatPipeline` 中统一 Pre-call 与 Post-call 触发 `block` 时的分级拒答分支：
  - `strict` 模式抛出 `SafetyViolationError`（HTTP `400`，`code="safety_policy_violation"`）；
  - `chat_compatible` 模式返回 HTTP `200` 拒答响应（非流式 JSON 或 SSE 流），响应头携带 `X-Maas-Safety-Action: blocked` 与 `X-Maas-Trace-Id`，且不向上游发起调用（Pre-call）或立即终止上游流并追加拒答分片（Post-call）。
- 确保所有安全动作均完整上报 `request_traces.safety_events` 与 `maas_safety_blocks_total{tenant, rule_type}`。

## Impact
- Affected specs: `safety-guardrails`
- Affected code:
  - `src/maas_gateway/modules/safety/refusal.py`（新增）
  - `src/maas_gateway/modules/safety/{schemas,service}.py`
  - `src/maas_gateway/pipeline/chat.py` & `src/maas_gateway/api/v1/chat.py`
  - `tests/unit/test_tiered_refusal_policy.py` & `tests/integration/test_tiered_refusal_api.py`
