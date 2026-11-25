# Design: add-reasoning-content-normalization

## Context

本设计实现路线图 **2.10 `add-reasoning-content-normalization`**（PRD `ADP-05`，依赖 `1.6`、`1.7`）。

## Architecture & Code Placement

| 文件路径 | 职责说明 |
| :--- | :--- |
| `src/maas_gateway/core/config.py` & `.env.example` | 新增 `adapter_reasoning_mode: Literal["separate", "strip", "passthrough"] = "separate"`（`MAAS_ADAPTER_REASONING_MODE`）。 |
| `src/maas_gateway/modules/adapters/reasoning.py` | 纯内存实现：`normalize_reasoning_message(message, *, mode)`（非流式）与 `ReasoningStreamParser(mode)`（流式状态机，处理跨 chunk 边界的 `<think>` / `</think>` 部分前缀缓存）。 |
| `src/maas_gateway/modules/adapters/openai_compat.py` & `qwen.py` & `service.py` & `main.py` | 注入 `reasoning_mode`，在 `parse_response()` 与流式 chunk 标准化链路中接入推理内容规范化（对 `capabilities.reasoning=True` 或含 `<think>`/`reasoning_content` 的响应生效）。 |

## Decisions

### 决策 1：流式跨 Chunk 标签边界处理
- `ReasoningStreamParser` 仅缓存最多 `len("</think>") - 1 = 7` 个可能构成标签前缀的尾部字符，确保普通正文零缓冲即时下发，同时准确识别被拆分到两个相邻 SSE chunk 中的 `<think>` 与 `</think>` 标签。
