# Spec Delta: prompt-tool-adapter

## Purpose

为 `prompt-tool-adapter` 增加推理模型 `<think>...</think>` 与 `reasoning_content` 的非流式及流式统一提取/剥离能力（ADP-05）。

## ADDED Requirements

### Requirement: 推理模型思考内容标准化 (ADP-05)

Adapter SHALL 支持按 `MAAS_ADAPTER_REASONING_MODE`（`separate | strip | passthrough`，默认 `separate`）统一处理推理模型输出的 `<think>...</think>` 标签与 `reasoning_content` 字段，覆盖非流式与 SSE 流式响应；流式处理 MUST 正确处理跨 chunk 拆分的标签边界并保持低延迟转发。

#### Scenario: separate 模式将 <think> 提取至 reasoning_content 并返回干净 content
- **GIVEN** 网关配置 `MAAS_ADAPTER_REASONING_MODE=separate`，上游返回 `content="<think>step 1</think>Final answer"`
- **WHEN** 客户端完成一次非流式对话请求
- **THEN** 响应中 `message.content` 为 `"Final answer"`，`message.reasoning_content` 为 `"step 1"`

#### Scenario: strip 模式剥离思考标签与 reasoning_content 仅返回纯 content
- **GIVEN** 网关配置 `MAAS_ADAPTER_REASONING_MODE=strip`，上游返回含 `<think>...</think>` 或 `reasoning_content` 字段的响应
- **WHEN** 客户端完成一次非流式或流式对话请求
- **THEN** 客户端仅收到剥离思考过程后的干净 `content`，不包含 `<think>` 标签与 `reasoning_content` 字段

#### Scenario: 流式响应跨 chunk 拆分 <think> 标签时正确分离内容
- **GIVEN** 网关配置 `MAAS_ADAPTER_REASONING_MODE=separate`，上游 SSE 依次下发 `"<thi"`、`"nk>plan</th"`、`"ink>Hello"`
- **WHEN** 客户端消费完整 SSE 流
- **THEN** 拼接后的 `delta.reasoning_content` 为 `"plan"`，拼接后的 `delta.content` 为 `"Hello"`
