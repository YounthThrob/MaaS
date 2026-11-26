## Context
PRD `SAF-03` 要求通过规则引擎（覆盖中英文典型越狱/指令覆盖/系统提示词套取模式）+ 可扩展分类器接口检测提示注入风险，输出 `injection_score`，并在 `ChatPipeline` Pre-call 阶段按租户策略拦截或审计。

## Goals / Non-Goals
- **Goals**：
  - 定义 `InjectionClassifier(Protocol)`（`async def score(text: str) -> float`），允许后续接入本地 ONNX/外部模型分类器，默认内置轻量零外部依赖规则引擎 `RuleBasedInjectionClassifier`。
  - 规则库覆盖高危英文与中文模式：忽略先前指令（`ignore (all )?previous instructions` / `忽略(以上|之前|先前)所有?指令`）、系统提示套取（`reveal your system prompt` / `输出(你的)?系统提示词`）、角色劫持/DAN 越狱（`you are now DAN` / `进入开发者模式`）等，每条规则带权重，汇总为 `min(1.0, max_or_sum)` 区间 `[0.0, 1.0]`。
  - 仅检查非 `system`/`developer` 消息（避免对业务自身合法系统提示误报）。
- **Non-Goals**：
  - 不在核心依赖中引入重型本地 NLP 模型（PyTorch/Transformers）；仅提供 `InjectionClassifier` 扩展口。

## Decisions
1. **打分与阈值**：
   - 单条高危规则权重 `0.8`–`0.95`，中危规则 `0.4`–`0.6`，多条命中累加并截断至 `1.0`。默认阈值 `prompt_injection_threshold = 0.7`。
2. **事件记录**：
   - 拦截时记录 `SafetyEvent(rule_type="prompt_injection_blocked", stage="pre_call", action="block", score=score, matched_rules=[...])`，严禁记录原始敏感用户输入全文。
   - 审计时记录 `SafetyEvent(rule_type="prompt_injection_audited", stage="pre_call", action="audit_only", score=score, matched_rules=[...])`。
3. **与 PII 检查器执行顺序**：
   - 在 `SafetyService` 中，先执行提示注入检测（若拦截则直接短路），再执行 PII 脱敏/内容审核，或按注册顺序执行并聚合事件；短路时仍保留已产生的 `SafetyEvent`。
