# Change: 租户管理员可以启用内容安全审核，从而阻止违法违规内容进出模型

## Why
企业生产环境必须对模型输入（Pre-call）和模型输出（Post-call）进行涉政、涉黄、暴恐、违法违规内容审核，既需要低延迟的本地敏感词库过滤，也需要预留异步 HTTP 外部审核 Hook 以便对接专业安全审核模型或云审核服务（PRD `SAF-04`）。

## What Changes
- 在 `maas_gateway.modules.safety` 中新增 `ContentModerationChecker`（`moderation.py`），包含：
  - 基于 Aho-Corasick 自动机（纯 Python 零外部依赖实现）+ 正则的本地分类敏感词引擎（支持 `politics` / `porn` / `violence` / `illegal` 等类别，并支持租户自定义补充词表）；
  - 可选的异步外部安全审核 Hook（`ModerationHook` Protocol + `HttpModerationHook`，复用 `httpx.AsyncClient`、显式超时、支持 `fail_open` / `fail_closed` 配置）。
- 扩展 `SafetyPolicy` 增加 `content_moderation_action`（`disabled | block | redact | audit_only`）、`content_moderation_categories` 与 `custom_blocked_words`。
- 在 `ChatPipeline` 的 Pre-call 与 Post-call 双阶段启用内容审核，并记录 `content_moderation_*` 安全事件。

## Impact
- Affected specs: `safety-guardrails`
- Affected code:
  - `src/maas_gateway/modules/safety/moderation.py`（新增）
  - `src/maas_gateway/modules/safety/{schemas,service}.py`
  - `src/maas_gateway/core/config.py` & `.env.example`（新增 `MAAS_SAFETY_MODERATION_HOOK_*` 配置）
  - `src/maas_gateway/main.py`
  - `tests/unit/test_content_moderation.py` & `tests/integration/test_content_moderation_api.py`
