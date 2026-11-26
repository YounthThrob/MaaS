## 1. 提示注入检测器与分类器接口（SAF-03）
- [ ] 1.1 在 `src/maas_gateway/modules/safety/schemas.py` 扩展 `SafetyPolicy` 增加 `prompt_injection_action` 与 `prompt_injection_threshold`。
- [ ] 1.2 新建 `src/maas_gateway/modules/safety/injection.py`，定义 `InjectionClassifier` Protocol、中英文规则打分器 `RuleBasedInjectionClassifier` 与 `PromptInjectionChecker`。
- [ ] 1.3 在 `src/maas_gateway/modules/safety/service.py` 注册 `PromptInjectionChecker`，在 Pre-call 阶段输出 `injection_score` 与 `SafetyEvent`。

## 2. 测试与验证
- [ ] 2.1 新增单元测试 `tests/unit/test_prompt_injection_guard.py`（覆盖中英文越狱/指令覆盖/套取系统提示、正常文本放行、自定义 `InjectionClassifier` 注入与 `system` 消息豁免）。
- [ ] 2.2 新增集成测试 `tests/integration/test_prompt_injection_api.py`（覆盖 `block` 拦截不调上游、`audit_only` 放行并记录 Trace 事件、Prometheus 拦截指标递增）。
- [ ] 2.3 运行 `ruff check`、`ruff format --check`、`mypy src` 与全量 `pytest`，确保全部通过且覆盖率达标。
