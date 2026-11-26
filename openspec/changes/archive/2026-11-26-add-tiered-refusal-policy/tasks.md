## 1. 分级拒答策略与响应构建（SAF-05）
- [x] 1.1 在 `src/maas_gateway/modules/safety/schemas.py` 扩展 `SafetyPolicy` 增加 `refusal_mode`（`strict | chat_compatible`）与 `refusal_message`。
- [x] 1.2 新建 `src/maas_gateway/modules/safety/refusal.py`，实现 OpenAI 兼容的非流式拒答响应体与 SSE 流式拒答事件生成器（`finish_reason="content_filter"`）。
- [x] 1.3 更新 `src/maas_gateway/pipeline/chat.py` 与 `src/maas_gateway/api/v1/chat.py`，接入 `strict` / `chat_compatible` 双模式拒答、Post-call 拦截替换以及 `X-Maas-Safety-Action` 响应头。

## 2. 测试与验证
- [x] 2.1 新增单元测试 `tests/unit/test_tiered_refusal_policy.py`（覆盖非流式/SSE 拒答格式、`strict` vs `chat_compatible` 策略分支）。
- [x] 2.2 新增集成测试 `tests/integration/test_tiered_refusal_api.py`（覆盖 Pre-call 非流式/流式 `200` 拒答、`400` 严格拒答、Post-call 替换、Trace 与指标记录）。
- [x] 2.3 运行 `ruff check`、`ruff format --check`、`mypy src` 与全量 `pytest`，确保全部通过且覆盖率达标。
