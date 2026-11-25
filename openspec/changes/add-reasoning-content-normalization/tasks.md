# Tasks

## 1. 配置与推理内容提取引擎

- [ ] 1.1 在 `src/maas_gateway/core/config.py` 新增 `adapter_reasoning_mode: Literal["separate", "strip", "passthrough"] = "separate"`，同步更新 `.env.example`。
- [ ] 1.2 新建 `src/maas_gateway/modules/adapters/reasoning.py`，实现非流式 `normalize_reasoning_message()` 与流式跨 chunk 状态机 `ReasoningStreamParser`。
- [ ] 1.3 编写单元测试 `tests/unit/test_reasoning_normalization.py`，覆盖 `test_adp05_separate_mode_extracts_think_tags`、`test_adp05_strip_mode_removes_think_and_reasoning_field`、`test_adp05_passthrough_preserves_raw_output` 与 `test_adp05_stream_parser_handles_split_think_tags`。

## 2. Adapter / Pipeline 装配、集成测试与门禁

- [ ] 2.1 在 `OpenAICompatibleAdapter`、`QwenAdapter`、`AdapterService`、`ChatPipeline` 与 `main.py` 中接入推理内容标准化（非流式与流式）。
- [ ] 2.2 编写集成测试 `tests/integration/test_reasoning_normalization_api.py`，覆盖 `test_adp05_api_non_streaming_separate_and_strip_200` 与 `test_adp05_api_streaming_split_think_tags_200`。
- [ ] 2.3 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过。
