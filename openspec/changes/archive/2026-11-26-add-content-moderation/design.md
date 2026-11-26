## Context
PRD `SAF-04` 要求同时支持本地敏感词库（AC 自动机/正则）与可选外部/本地轻量安全审核模型（Guardrail HTTP Hook），覆盖 Pre-call 与 Post-call 双阶段。

## Goals / Non-Goals
- **Goals**：
  - 使用纯 Python 实现轻量 Aho-Corasick 自动机（无 C 扩展与新依赖），在 O(N) 线性时间内完成多类别敏感词匹配，单次检查耗时 < 1 ms。
  - 词库默认内置安全脱敏的测试/示例分类词条，并支持通过租户 `SafetyPolicy.custom_blocked_words` 或配置字典扩展。
  - 实现 `ModerationHook` Protocol 与 `HttpModerationHook`（POST JSON `{"stage": "pre_call"|"post_call", "text": "..."}` → 期望 `{"flagged": bool, "categories": [...], "score": float}`），配置项：
    - `MAAS_SAFETY_MODERATION_HOOK_URL`（默认空，不启用）
    - `MAAS_SAFETY_MODERATION_HOOK_TIMEOUT_SECONDS`（默认 `2.0`）
    - `MAAS_SAFETY_MODERATION_HOOK_FAIL_OPEN`（默认 `true`，外部审核超时/故障时放行并记告警日志；设为 `false` 时拒绝）
  - 支持 `redact` 动作：将命中的敏感词替换为 `[CONTENT_REDACTED]` 后放行；`block` 动作直接阻断；`audit_only` 仅记录事件。
- **Non-Goals**：
  - 不在仓库中包含真实大规模敏感政治词库文件（避免合规与仓库体积问题），采用结构化词库加载机制 + 明显占位测试词。

## Decisions
1. **双阶段执行**：
   - Pre-call：检查所有非 `system` 消息正文；命中时按 `content_moderation_action` 处理。
   - Post-call（非流式）：检查 assistant `content`；命中且策略为 `block` 时拦截输出，`redact` 时替换敏感词。
   - Post-call（流式）：对每个 chunk 增量扫描敏感词；命中且 `redact` 时原地替换，命中且 `block` 时终止上游流并发送安全事件（具体友好拒答分片在 3.4 完善）。
2. **日志与 Trace 脱敏**：
   - `SafetyEvent` 仅记录命中的 `categories` 与 `stage`，严禁在日志或 Trace 中回显原始违规词原文。
