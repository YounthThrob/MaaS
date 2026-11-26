## Context
PRD `SAF-05` 要求根据租户配置执行 `block`（返回标准安全拒答模板，HTTP `200` 兼容聊天客户端或 HTTP `400` 严格模式，可配置）、`redact`（脱敏放行）或 `audit_only`（仅记录安全事件不拦截）。

## Goals / Non-Goals
- **Goals**：
  - 统一 `SafetyPolicy` 中的拒答响应契约：`refusal_mode: Literal["strict", "chat_compatible"] = "strict"`，`refusal_message: str = "I'm sorry, I cannot assist with that request due to safety policy."`。
  - `chat_compatible` 非流式响应返回标准 OpenAI `chat.completion` JSON：`choices[0].message = {"role": "assistant", "content": refusal_message}`，`choices[0].finish_reason = "content_filter"`，`usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}`。
  - `chat_compatible` SSE 流式响应发送两条标准 `chat.completion.chunk`（首块含 `role="assistant"` 与 `content=refusal_message`，末块含 `finish_reason="content_filter"`）加 `data: [DONE]\n\n`。
  - Post-call 阶段（非流式）触发 `block` 时：在 `chat_compatible` 模式下将模型输出替换为拒答文案并标记 `finish_reason="content_filter"`；在 `strict` 模式下返回 HTTP `400`。
  - 所有被安全拦截的请求均写入 `X-Maas-Safety-Action` 响应头（`blocked | redacted | audited`），并确保 Trace 与 Prometheus 指标完整记录。
- **Non-Goals**：
  - 不对安全拒答本身收取额外模型费用（Pre-call 拦截时 Billing 不落账；Post-call 拦截时上游已实际消耗 Token，仍按实际 usage 计费以保证成本核算真实）。

## Decisions
1. **默认模式选择**：
   - `refusal_mode` 默认为 `"strict"`（HTTP `400`），与 3.1–3.3 的既有集成测试完全兼容；租户可通过 `PUT /admin/v1/tenants/{tenant_id}/safety-policy` 显式切换为 `"chat_compatible"`（HTTP `200`）。
2. **Header 扩展**：
   - 按 `AGENTS.md §7` 约定，使用 `X-Maas-Safety-Action` 传递安全处理结果，不修改 OpenAI 标准字段语义。
