# Change: 租户管理员可以开启提示注入拦截，从而防止系统提示被套取或指令被覆盖

## Why
面向业务应用的 LLM 网关极易遭受 Prompt Injection（越狱、覆盖系统指令、套取系统提示词）攻击。网关需要在 Pre-call 阶段对用户输入进行注入风险评估与拦截，降低模型越权执行或泄露业务 Prompt 的风险（PRD `SAF-03`）。

## What Changes
- 在 `maas_gateway.modules.safety` 中新增 `PromptInjectionChecker`（规则引擎 + 可扩展 `InjectionClassifier` Protocol），对 `user` / `tool` 等非系统消息计算风险分 `injection_score`（`0.0`–`1.0`）。
- 扩展 `SafetyPolicy` 增加 `prompt_injection_action`（`disabled | block | audit_only`）与 `prompt_injection_threshold`（默认 `0.7`）。
- 当风险分达到阈值且策略为 `block` 时在 Pre-call 阶段拦截请求，不调用上游模型，并在 Trace 中记录 `safety_event="prompt_injection_blocked"` 及命中规则与风险分；策略为 `audit_only` 时放行但记录 `prompt_injection_audited`。

## Impact
- Affected specs: `safety-guardrails`
- Affected code:
  - `src/maas_gateway/modules/safety/injection.py`（新增）
  - `src/maas_gateway/modules/safety/{schemas,service}.py`
  - `tests/unit/test_prompt_injection_guard.py` & `tests/integration/test_prompt_injection_api.py`
