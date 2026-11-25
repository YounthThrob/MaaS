# Proposal: 业务开发者可以调用推理模型而只拿到干净的 `content`，从而无需自行处理思考标签

## Why

作为**业务开发者**，我希望调用 DeepSeek-R1、QwQ、Qwen3 等推理模型时，网关能够按配置策略统一提取或剥离上游返回的 `<think>...</think>` 标签与 `reasoning_content` 字段，使只期待纯净 `content`（尤其是下游 JSON 解析、客服展示或传统 OpenAI SDK）的业务方无需自行编写正则解析思考过程，同时允许需要的调用方保留结构化的 `reasoning_content` 字段。

Phase 1 已完成 OpenAI/Qwen 透传、Tool Calling 与 JSON Schema 适配，但尚未处理推理模型的思考过程内容（`ADP-05`）。本 Change 落地 **PRD `ADP-05`**，路线图编号 **2.10**（依赖 `1.6`、`1.7`）。

## What Changes

- **可配置推理内容提取策略**：在 `Settings` 与 `.env.example` 新增 `MAAS_ADAPTER_REASONING_MODE`（`separate | strip | passthrough`，默认 `separate`）：
  - `separate`：从 `content` 中提取 `<think>...</think>` 到独立 `reasoning_content` 字段，保留干净的 `content`；上游已提供 `reasoning_content` 时保持原样。
  - `strip`：剥离 `<think>...</think>` 与 `reasoning_content`，仅向客户端返回干净的 `content`。
  - `passthrough`：完全透传上游原始输出不做改动。
- **非流式与 SSE 流式双支持**：
  - 非流式：在 `OpenAICompatibleAdapter.parse_response()` 中统一处理 `choices[].message`。
  - SSE 流式：引入轻量逐块状态机 `ReasoningStreamParser`（处理跨 chunk 拆分的 `<think>` / `</think>` 标签），保持零缓冲逐块下发。

## Capabilities

### New Capabilities
- 无。

### Modified Capabilities
- `prompt-tool-adapter`: 为推理模型输出新增 `<think>...</think>` 与 `reasoning_content` 统一提取与剥离适配（非流式 + 流式状态机）。

## Out of Scope
- 推理模型深度思考预算（`reasoning_effort`）控制与自定义思考提示词注入。

## Impact
- **对外 API**：数据面标准 `content` 字段保持 OpenAI 兼容，`separate` 模式下提供扩展字段 `reasoning_content`。
- **数据库 Schema**：无。
- **新增依赖**：无。
