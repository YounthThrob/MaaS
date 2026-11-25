# Tasks

## 1. 配置、错误类型与 `response_format` 请求模型

- [x] 1.1 在 `src/maas_gateway/core/config.py` 新增 `adapter_validate_structured_output: bool = False`（`MAAS_ADAPTER_VALIDATE_STRUCTURED_OUTPUT`）与 `adapter_vllm_guided_decoding_mode: Literal["response_format", "guided_json"] = "response_format"`（`MAAS_ADAPTER_VLLM_GUIDED_DECODING_MODE`），同步更新 `.env.example`；在 `src/maas_gateway/core/errors.py` 新增 `ResponseFormatNotSupportedError`（400，`invalid_request_error`，`response_format_not_supported`）与 `InvalidStructuredOutputError`（502，`api_error`，`invalid_structured_output`）。验证方式：运行 `uv run mypy src` 无报错且确认配置项默认值加载正确。
- [x] 1.2 在 `src/maas_gateway/modules/adapters/schemas.py` 定义 `TextResponseFormat`、`JsonObjectResponseFormat`、`JsonSchemaSpec`（`schema_` 字段配合 `alias="schema"` 与 `populate_by_name=True`）、`JsonSchemaResponseFormat` 及判别联合类型 `ResponseFormat`，并挂载至 `ChatCompletionRequest.response_format: ResponseFormat | None = None`。验证方式：`model_dump(by_alias=True, exclude_none=True)` 精确还原 OpenAI `"schema"` 字段且 `uv run mypy src` 通过。
- [x] 1.3 编写单元测试 `tests/unit/test_structured_output_schemas.py`，覆盖 `test_adp04_valid_response_format_types_accepted`（`text`、`json_object`、完整 `json_schema`）与 `test_adp04_invalid_response_format_returns_400`（缺失 `schema`、空 `name`、非法 `type` 等）。验证方式：运行 `uv run pytest tests/unit/test_structured_output_schemas.py` 全部通过。

## 2. 结构化输出能力校验与上游 Guided Decoding 适配

- [x] 2.1 新增 `src/maas_gateway/modules/adapters/structured_output.py`，实现 `StructuredOutputConfig`、`validate_model_supports_response_format`（`json_object` / `json_schema` 要求 `capabilities.json_schema=True`，`text` 直接放行）与 `adapt_response_format_payload`（默认模式保留规范化 `response_format`；`provider="vllm"` 且 `guided_json` 模式下对 `type="json_schema"` 映射为顶层 `guided_json` 并移除 `response_format`）。验证方式：模块保持纯内存无 IO，`uv run mypy src` 零错误。
- [x] 2.2 编写单元测试 `tests/unit/test_structured_output_adaptation.py`，覆盖 `test_adp04_unsupported_model_response_format_returns_400`、`test_adp04_unsupported_model_allows_text_response_format`、`test_adp04_vllm_default_passthrough_json_schema`、`test_adp04_openai_compat_passthrough_json_object` 与 `test_adp04_vllm_guided_json_mode_maps_schema`。验证方式：运行 `uv run pytest tests/unit/test_structured_output_adaptation.py` 全部通过。

## 3. 非流式输出 JSON 合法性校验与 Adapter / Pipeline 装配

- [x] 3.1 在 `src/maas_gateway/modules/adapters/structured_output.py` 实现 `validate_structured_output_response`：校验非流式普通文本候选的 `message.content` 可经 `json.loads` 解析（`json_object` 与声明 `type="object"` 的 `json_schema` 要求根节点为 `dict`）；跳过 `finish_reason="tool_calls"` 或非空 `message.refusal`；校验失败抛出 `InvalidStructuredOutputError` 并记录仅含 `trace_id`/`model_id`/错误摘要的结构化日志（严禁打印原文内容）。验证方式：`uv run mypy src` 通过且无正文泄露。
- [x] 3.2 扩展 `src/maas_gateway/modules/adapters/base.py`（`ChatAdapter.parse_response` 新增向后兼容关键字参数 `*, request: ChatCompletionRequest | None = None`）、`openai_compat.py`（注入 `StructuredOutputConfig`，在 `build_request` 与 `parse_response` 中接入结构化输出逻辑）、`service.py`（装配 `StructuredOutputConfig`）、`pipeline/chat.py`（调用 `parse_response` 时透传 `request=request`，不改变管道对外行为）及 `main.py`（从 `Settings` 组装配置传入 `AdapterService`）。验证方式：1.6 既有单元与集成测试全部回归通过。
- [x] 3.3 编写单元测试 `tests/unit/test_structured_output_validation.py`，覆盖 `test_adp04_output_validation_passes_valid_json`、`test_adp04_output_validation_rejects_invalid_json_with_502`、`test_adp04_output_validation_disabled_passes_through_raw_output` 与 `test_adp04_output_validation_skips_tool_calls_and_refusal`。验证方式：运行 `uv run pytest tests/unit/test_structured_output_validation.py` 全部通过。

## 4. 端到端集成验证与全量质量门禁

- [x] 4.1 编写集成测试 `tests/integration/test_structured_output_api.py`（临时 SQLite + `respx` mock 上游），通过 `POST /v1/chat/completions` 端到端验证 `ADP-04` 全部场景（`test_adp04_api_invalid_response_format_400`、`test_adp04_api_model_not_supported_400`、`test_adp04_api_text_format_allowed_on_non_json_model_200`、`test_adp04_api_vllm_json_schema_passthrough_200`、`test_adp04_api_deepseek_json_object_passthrough_200`、`test_adp04_api_vllm_guided_json_mode_200`、`test_adp04_api_output_validation_valid_200`、`test_adp04_api_output_validation_invalid_502`、`test_adp04_api_output_validation_disabled_200`、`test_adp04_api_output_validation_skips_tool_calls_and_refusal_200`），校验状态码、OpenAI 错误格式及 `X-Maas-Trace-Id` / `X-Maas-Model-Used` 响应头。验证方式：运行 `uv run pytest tests/integration/test_structured_output_api.py` 全部通过。
- [x] 4.2 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过，确认代码规范、严格类型检查、全部测试及覆盖率均满足 `AGENTS.md` §6 门禁要求。
