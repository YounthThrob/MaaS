## 1. 配置与内容审核引擎（SAF-04）
- [ ] 1.1 在 `src/maas_gateway/core/config.py` 与 `.env.example` 新增 `MAAS_SAFETY_MODERATION_HOOK_URL`、`MAAS_SAFETY_MODERATION_HOOK_TIMEOUT_SECONDS` 与 `MAAS_SAFETY_MODERATION_HOOK_FAIL_OPEN`。
- [ ] 1.2 在 `src/maas_gateway/modules/safety/schemas.py` 扩展 `SafetyPolicy` 增加 `content_moderation_action`、`content_moderation_categories` 与 `custom_blocked_words`。
- [ ] 1.3 新建 `src/maas_gateway/modules/safety/moderation.py`，实现纯 Python Aho-Corasick 匹配器、`ModerationHook` Protocol、`HttpModerationHook` 与 `ContentModerationChecker`（支持 Pre-call 与 Post-call）。

## 2. 管线集成与测试验证
- [ ] 2.1 在 `src/maas_gateway/modules/safety/service.py` 与 `src/maas_gateway/main.py` 注册 `ContentModerationChecker`（注入共享 `httpx.AsyncClient`）。
- [ ] 2.2 新增单元测试 `tests/unit/test_content_moderation.py`（覆盖 AC 自动机多词匹配、Pre/Post-call 拦截与脱敏、`HttpModerationHook` 命中及超时 `fail_open`/`fail_closed`）。
- [ ] 2.3 新增集成测试 `tests/integration/test_content_moderation_api.py`（覆盖输入阻断、输出脱敏、外部 Hook 模拟与 Trace/指标记录）。
- [ ] 2.4 运行 `ruff check`、`ruff format --check`、`mypy src` 与全量 `pytest`，确保全部通过且覆盖率达标。
