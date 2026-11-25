# Tasks

## 1. 配置、错误类型与 Adapter DTO 扩展

- [x] 1.1 在 `src/maas_gateway/core/config.py` 中新增 `MAAS_TOOL_CALL_FALLBACK_MODE`（默认 `"error"`，可选 `"prompt_json"`）与 `MAAS_SCENE_SYSTEM_PROMPTS`（默认 `{}`）配置项，并同步更新 `.env.example`（验证：单元测试加载默认与自定义环境变量并通过 `uv run mypy src`）
- [x] 1.2 在 `src/maas_gateway/core/errors.py` 中新增 `ToolsNotSupportedError`（HTTP `400`，`error.type="invalid_request_error"`，`error.code="tools_not_supported"`），在 `modules/adapters/schemas.py` 与 `base.py` 中补充 `ToolDefinition`、`FunctionDefinition`、`ToolCall`、`FunctionCall`、`AdapterContext` DTO 并扩展 `ChatAdapter` 可选 `context` 参数（验证：`uv run mypy src` 零错误且不破坏 1.6 既有测试）

## 2. Prompt 消息序列规范化与场景模板注入 (ADP-02)

- [x] 2.1 新建 `src/maas_gateway/modules/adapters/prompt.py` 实现 `PromptNormalizer`，支持 `developer → system` 角色映射、多条 `system` 消息按序以 `\n\n` 合并至首部单条 `system`、兼容多模态文本片段数组，以及按 `X-Maas-Scene` 前置注入场景系统提示模板（验证：静态类型检查通过且纯函数无副作用）
- [x] 2.2 在 `tests/unit/test_prompt_normalizer.py` 中编写单元测试覆盖全部 ADP-02 场景：`test_adp02_merge_multiple_system_and_developer_messages`、`test_adp02_user_only_messages_no_empty_system_inserted`、`test_adp02_inject_scene_system_prompt_prefix`、`test_adp02_unconfigured_scene_keeps_messages_unchanged`（验证：`uv run pytest tests/unit/test_prompt_normalizer.py` 全绿）

## 3. Tool Calling 能力校验、响应标准化与 Prompt JSON 降级 (ADP-03)

- [x] 3.1 新建 `src/maas_gateway/modules/adapters/tools.py` 实现 `ToolCallAdapter`，包含请求侧 `capabilities.tool_calling` 校验与 `tools`/`tool_choice` 结构校验、响应侧 `tool_calls` 规范化（补全 `call_<hex>` `id`、校验 `type`/`name`、dict `arguments` 序列化、非法 JSON 抛 `502 upstream_error`、`finish_reason="tool_calls"` 同步）以及 `prompt_json` 降级指令生成与 JSON 响应解析（验证：模块独立可测且通过 `uv run mypy src`）
- [x] 3.2 在 `tests/unit/test_tool_call_adapter.py` 中编写单元测试覆盖全部 ADP-03 场景：`test_adp03_tools_not_supported_returns_400`、`test_adp03_invalid_tools_format_returns_400`、`test_adp03_native_tools_and_tool_choice_passthrough`、`test_adp03_normalize_tool_calls_id_and_dict_arguments`、`test_adp03_malformed_tool_call_arguments_returns_502`、`test_adp03_prompt_json_fallback_parses_tool_calls`、`test_adp03_prompt_json_fallback_returns_plain_text`（验证：`uv run pytest tests/unit/test_tool_call_adapter.py` 全绿）

## 4. QwenAdapter 集成与模型级适配器路由 (ADP-01)

- [x] 4.1 新建 `src/maas_gateway/modules/adapters/qwen.py` 实现 `QwenAdapter`，并在 `openai_compat.py`、`service.py`、`pipeline/chat.py` 与 `api/v1/chat.py` 中接入 `PromptNormalizer`、`ToolCallAdapter`、模型级 `resolve_adapter(model)`（匹配 `provider="qwen"` 及 `vllm`/`sglang` 托管的 Qwen 系列）与可选 `X-Maas-Scene` 请求头透传（验证：不改变 1.6 既有对外行为，`uv run mypy src` 通过）
- [x] 4.2 在 `tests/integration/test_prompt_tool_adaptation.py` 中使用临时 SQLite + `respx` mock 上游编写端到端集成测试，覆盖 `test_adp01_qwen_vllm_developer_role_and_tool_calling`、`test_adp01_qwen_provider_explicit_adaptation` 以及经 `POST /v1/chat/completions` 的场景头注入、`400 tools_not_supported`、`502 upstream_error` 与 `prompt_json` 降级全链路验证（验证：`uv run pytest tests/integration/test_prompt_tool_adaptation.py` 全绿）

## 5. 质量门禁与全量回归验证

- [x] 5.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 确认代码风格、严格类型检查与全部单元/集成测试全部通过（验证：命令退出码为 0 且覆盖率达标）
