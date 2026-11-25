# Design

## Context

本 Change（路线图 1.9）基于已完成的基础非流式对话代理 **1.6 `add-chat-completions-proxy`** 进行扩展。1.6 已建立 `pipeline/chat.py`（`ChatPipeline`）以及 `modules/adapters/` 下的可插拔协议 `ChatAdapter`、`OpenAICompatibleAdapter` 与 `AdapterService`。动机与范围见 [proposal.md](./proposal.md)，外部契约见 [specs/prompt-tool-adapter/spec.md](./specs/prompt-tool-adapter/spec.md)。

核心工程约束（来自 `AGENTS.md` 与 `openspec/roadmap.md` 共享约定第 10 条）：
- 严格遵循分层依赖：`api → pipeline → modules/*/service → modules/*/repository → core`，禁止跨模块访问 ORM/repository，路由层不写业务逻辑。
- **扩展边界**：本 Change 聚焦在 `modules/adapters/` 内扩展（配合 `core/config.py` 与 `core/errors.py` 的最小配置/错误码补充），不改动 `pipeline/chat.py` 的对外鉴权、模型解析、路由响应头与错误处理行为。
- 能力不支持时必须返回 HTTP `400` OpenAI 错误格式（`error.type="invalid_request_error"`，`error.code="tools_not_supported"`）。
- 全异步、零阻塞 IO、零新增第三方依赖，`mypy --strict` 零错误，热路径禁止查库，网关附加开销 P99 < 30 ms。

## Goals / Non-Goals

**Goals:**
- 在 `modules/adapters/` 中实现可插拔的 `QwenAdapter`，并通过 `AdapterService` 对 `provider="qwen"` 及托管 Qwen 系列的 `vllm`/`sglang` 模型自动匹配生效，同时保持面向 `AnthropicAdapter` 等后续厂商的协议扩展性。
- 实现无状态、可复用的 `PromptNormalizer`，统一处理 `developer → system` 角色映射、多条 `system` 消息按序合并及基于 `X-Maas-Scene` 的场景系统提示前置注入。
- 实现无状态、可复用的 `ToolCallAdapter`，统一执行 `capabilities.tool_calling` 前置校验、合法 `tools`/`tool_choice` 透传、上游 `tool_calls` 响应结构校验与标准化，以及可选的 Prompt JSON 工具调用降级编解码。
- 保持 1.6 已有 `OpenAICompatibleAdapter` 与 `ChatPipeline` 向后兼容，且请求侧规范化逻辑可被 1.7 流式代理无缝复用。

**Non-Goals:**
- 不实现 `response_format`（`json_object`/`json_schema`）透传与校验（1.10 负责）。
- 不实现 SSE 流式 `tool_calls` 增量分片拼接（1.7 负责流式主干）。
- 不实现推理模型 `<think>...</think>` 与 `reasoning_content` 提取（2.10 负责）。
- 不实现 `AnthropicAdapter` 外部 HTTP 协议转换（仅保持注册表扩展点）。

## Architecture & Code Placement

### 目录与文件落位（`src/maas_gateway/`）

```text
src/maas_gateway/
├── core/
│   ├── config.py                        # 修改：新增 MAAS_TOOL_CALL_FALLBACK_MODE 与 MAAS_SCENE_SYSTEM_PROMPTS 配置项
│   └── errors.py                        # 修改：新增 ToolsNotSupportedError (400, invalid_request_error, tools_not_supported)
├── api/
│   └── v1/
│       └── chat.py                      # 微调：读取可选请求头 X-Maas-Scene 并透传给 ChatPipeline（默认 None）
├── pipeline/
│   └── chat.py                          # 微调：将可选 scene 透传至 AdapterContext，并通过 AdapterService.resolve_adapter(model) 获取适配器，不改变任何对外行为
└── modules/
    └── adapters/
        ├── schemas.py                   # 修改：补充 ToolDefinition/FunctionDefinition/ToolChoice/ToolCall/FunctionCall/AdapterContext DTO，允许 role="developer"
        ├── base.py                      # 微调：ChatAdapter Protocol 的 build_request/parse_response 增加可选 context: AdapterContext | None = None
        ├── prompt.py                    # 新增：PromptNormalizer（developer→system、多 system 合并、场景模板注入）
        ├── tools.py                     # 新增：ToolCallAdapter（能力校验、tools 校验、响应 tool_calls 标准化、Prompt JSON 降级编解码）
        ├── qwen.py                      # 新增：QwenAdapter（针对 Qwen 系列组合 OpenAICompatibleAdapter + Qwen 规范化策略）
        ├── openai_compat.py             # 修改：集成 PromptNormalizer 与 ToolCallAdapter，保留原生 openai 的 developer 角色语义
        └── service.py                   # 修改：AdapterService 新增 resolve_adapter(model) 模型级匹配并注册 QwenAdapter
```

同时更新 `.env.example`，补充 `MAAS_TOOL_CALL_FALLBACK_MODE` 与 `MAAS_SCENE_SYSTEM_PROMPTS` 示例。

### 模块内部处理链路

```text
AdapterService.resolve_adapter(model)
  ├─ provider == "qwen" 或 (provider in {"vllm","sglang"} 且 model_id/upstream_model 含 "qwen") → QwenAdapter
  ├─ 其他已注册 provider（vllm/sglang/openai/deepseek） → OpenAICompatibleAdapter
  └─ 未注册 provider（如预留的 anthropic） → 502 upstream_error（沿用 1.6）

adapter.build_request(request, model, api_key, context=AdapterContext(scene=..., fallback_mode=...))
  ├─ 1. ToolCallAdapter.prepare_request(request, model, fallback_mode)
  │     ├─ 无 tools/tool_choice → 原样放行
  │     ├─ 校验 tools/tool_choice 结构合法性（非法 → 400 invalid_request_error）
  │     ├─ capabilities.tool_calling == True → 透传 tools/tool_choice
  │     ├─ capabilities.tool_calling == False 且 fallback_mode == "error" → 400 tools_not_supported
  │     └─ capabilities.tool_calling == False 且 fallback_mode == "prompt_json"
  │           → 生成工具调用 JSON 系统指令，剥离请求体 tools/tool_choice，在 context 标记降级激活
  ├─ 2. PromptNormalizer.normalize_messages(messages, ...)
  │     ├─ 若目标不支持 developer role（Qwen / vllm / sglang / deepseek）→ developer 映射为 system
  │     ├─ 合并场景提示模板（X-Maas-Scene 命中时前置）+ 原有 system/developer 内容 + 降级工具指令（如有）
  │     └─ 按原始顺序以 "\n\n" 合并为首部单条 system 消息，保留其余消息顺序
  └─ 3. 构造 UpstreamRequest（model → upstream_model，沿用 1.6 鉴权头与 URL 规则）

adapter.parse_response(raw_body, model, context=...)
  ├─ 1. 沿用 1.6 基础 OpenAI 响应解析与 model → model_id 规范化
  ├─ 2. 若 context 标记 Prompt JSON 降级激活且响应无原生 tool_calls
  │     → 尝试从 choices[].message.content 提取约定 JSON 工具调用并转为标准 tool_calls
  └─ 3. 若存在 choices[].message.tool_calls
        → ToolCallAdapter.normalize_response_tool_calls(...)：补全 call_<hex> id、校验 type/name、
          规范化 arguments 为合法 JSON 字符串（损坏则抛 502 upstream_error）、同步 finish_reason="tool_calls"
```

### 数据库 Schema 与迁移

本 Change **不涉及任何数据库表新增或字段变更**，无需新增 Alembic 迁移脚本：
- 模型是否支持原生工具调用直接读取 1.2 建立的 `model_registry.capabilities["tool_calling"]`（经 `RegistryService` 进程内只读快照获取）。
- 场景系统提示模板与工具降级开关通过 `core/config.py` 的 `Settings`（环境变量 `MAAS_*`）加载，启动时解析并缓存于内存。

## Decisions

### Decision 1: Qwen 模型自动识别策略（`provider` + `upstream_model` 双维度匹配）
- **决策**：在 `AdapterService.resolve_adapter(model)` 中，当 `model.provider == "qwen"`，或 `model.provider in {"vllm", "sglang"}` 且 `model.upstream_model` 或 `model.model_id` 包含 `"qwen"`（大小写不敏感）时，自动选择 `QwenAdapter`。
- **理由**：PRD 中私有 RTX 4090 节点以 `provider="vllm"`、`upstream_model="Qwen2.5-14B-Instruct-AWQ"` 注册，同时未来也可能接入云端 `provider="qwen"`。双维度匹配可保证无需管理员额外改动 `provider` 字段即可自动触发 Qwen 专属适配。
- **备选方案**：仅要求管理员将 `provider` 设为 `"qwen"` 才走 `QwenAdapter`。放弃原因：与 PRD 现有 vLLM 注册约定不一致，容易遗漏导致 `developer` 角色报错。

### Decision 2: `developer` 角色映射与多 `system` 消息合并规则
- **决策**：对于 `QwenAdapter` 以及 `vllm`/`sglang`/`deepseek` 等非原生支持 OpenAI 新版 `developer` role 的上游，将所有 `role="developer"` 映射为 `role="system"`；对于 `QwenAdapter`（及需要单条前置系统提示的模型），将所有 `system`（含转换后的 `developer`）消息按原序以 `"\n\n"` 拼接为首部单条 `system` 消息；若存在场景模板（`X-Maas-Scene`），置于合并后的系统消息最前面；若存在 Prompt JSON 工具指令，追加于系统消息末尾。对原生 `provider="openai"` 保留 `developer` 角色不强制改写。
- **理由**：Qwen2.5 Chat Template（Jinja2）默认仅识别首条 `system` 消息且不识别 `developer` 角色；将场景模板置于最前、用户系统指令居中、工具协议置于末尾既符合常见 Prompt 优先级，又能保证业务方原始指令不被覆盖。
- **备选方案**：将非首部的 `system` 消息转换为 `user` 消息。放弃原因：会改变系统指令的权威层级，导致模型行为漂移。

### Decision 3: `capabilities.tool_calling=false` 的默认阻断与 Prompt JSON 降级协议
- **决策**：`MAAS_TOOL_CALL_FALLBACK_MODE` 默认值为 `"error"`，当 `capabilities.tool_calling` 为 `False` 且请求携带 `tools`/`tool_choice` 时，直接抛出 `ToolsNotSupportedError`（HTTP `400`，`error.type="invalid_request_error"`，`error.code="tools_not_supported"`），不发起上游请求。当显式配置为 `"prompt_json"` 时，注入约定 JSON 输出协议（要求模型在需要调用工具时输出 `{"tool_calls": [{"name": "...", "arguments": {...}}]}`，支持纯 JSON 或 ```json 代码块包裹），移除请求体中的 `tools`/`tool_choice`，并在响应侧解析还原为标准 OpenAI `tool_calls`；若模型输出普通自然语言文本，则按普通对话返回，不报错。
- **理由**：默认严格报错与 `openspec/roadmap.md` 共享设计约定第 10 条完全一致，避免隐式改写提示词引发不可预期费用或幻觉；同时通过显式配置开关满足 PRD `ADP-03` 的降级适配需求。
- **备选方案**：默认自动降级为 Prompt JSON。放弃原因：违反共享约定第 10 条（能力不支持返回 400 `tools_not_supported`），且对不支持工具调用的小模型盲目注入工具 Prompt 可能导致不稳定输出。

### Decision 4: 上游 `tool_calls` 响应严格校验与容错归一化边界
- **决策**：对上游返回的每条 `tool_calls` 执行“可安全归一则修正，语义损坏则 502 拦截”策略：
  - 缺失或空 `id` → 生成 `f"call_{uuid.uuid4().hex[:24]}"`
  - 缺失 `type` → 补全 `"function"`（若存在且非 `"function"` 则报 502）
  - `function.name` 缺失或为空字符串 → 映射为 `502 upstream_error`
  - `function.arguments` 为 `dict` → 序列化为 `json.dumps(args, ensure_ascii=False, separators=(",", ":"))`
  - `function.arguments` 为 `str` → 执行 `json.loads` 校验其为合法 JSON（失败则映射为 `502 upstream_error`）
  - 存在非空 `tool_calls` 时，将 `choice.finish_reason` 规范化为 `"tool_calls"`。
- **理由**：vLLM Hermes parser 在部分版本/模型上偶发返回 dict 类型 `arguments` 或 `finish_reason="stop"`，安全归一化可保障 OpenAI SDK 稳定解析；而截断/损坏的 JSON 绝不应透传给业务方引发下游崩溃，应按上游错误返回 `502`（并在 Phase 2 触发 Fallback）。
- **备选方案**：完全不做响应校验直接透传。放弃原因：无法满足 PRD `ADP-03`「校验返回结构」与验收场景「返回的 `tool_calls` 符合标准 OpenAI Schema」的要求。

### Decision 5: `AdapterContext` 可选参数设计以零侵入兼容 1.6 与 1.7
- **决策**：在 `modules/adapters/schemas.py` 定义轻量不可变/请求级 `AdapterContext(scene: str | None = None, tool_fallback_active: bool = False)`，作为 `ChatAdapter.build_request` 与 `parse_response` 的可选关键字参数（默认 `None`）。`api/v1/chat.py` 仅读取可选请求头 `X-Maas-Scene` 传入 `ChatPipeline`，管道对外接口与行为保持不变。
- **理由**：避免引入全局状态或污染 `ChatCompletionRequest` 的 OpenAI 标准字段，同时让 1.7 流式代理可直接复用 `build_request` 的 Prompt 与 Tool 规范化产物。
- **备选方案**：将 `scene` 塞入 `ChatCompletionRequest` 请求体字段。放弃原因：违反 `AGENTS.md` §7（扩展信息通过 `X-Maas-*` 头传递，不得修改 OpenAI 标准字段语义）。

## Hot-Path Performance & Caching

- **零数据库与网络 IO**：`PromptNormalizer` 与 `ToolCallAdapter` 均为纯内存字符串与字典/JSON 操作；`capabilities.tool_calling` 来自 1.2 的进程内只读模型快照；`MAAS_SCENE_SYSTEM_PROMPTS` 与 `MAAS_TOOL_CALL_FALLBACK_MODE` 在应用启动时通过 `Settings` 一次性解析为内存字典/枚举，热路径 `O(1)` 读取。
- **附加延迟评估**：单次请求的消息遍历、合并及 `tool_calls` JSON 校验耗时预计 `< 0.5 ms`（即使包含数十个工具定义也在 1 ms 内），叠加 1.6 的 `< 3 ms` 代理开销后，总 `gateway_overhead_ms` 远低于 P99 < 30 ms 目标。
- **对象分配控制**：无 `tools`、无 `developer`、单条/无 `system` 且无 `X-Maas-Scene` 的普通对话请求走快速路径，避免不必要的深拷贝与 JSON 序列化。

## Assumptions

1. **依赖前置假设**：Change 1.6（`add-chat-completions-proxy`）已按其 `design.md` 实现 `ChatAdapter`、`OpenAICompatibleAdapter`、`AdapterService` 与 `ChatPipeline`。
2. **多模态 content 兼容**：若 `system`/`developer` 消息的 `content` 为文本片段数组（OpenAI `[{"type":"text","text":"..."}]` 格式），在合并时提取其中的文本片段拼接；纯字符串直接拼接。
3. **场景模板配置方式**：Phase 1 通过环境变量 `MAAS_SCENE_SYSTEM_PROMPTS`（JSON 映射，如 `{"coding":"..."}`）配置场景系统提示，默认为空字典（不隐式改变未配置场景的提示词）；动态控制面管理留待后续迭代。
4. **Prompt JSON 降级范围**：仅在非流式模式下解析模型正文中的约定 JSON 工具调用块；流式模式下的降级响应透传由 1.7 及后续流式解析器承接。
5. **模型匹配规则优先级**：显式 `provider="qwen"` 优先于 `vllm`/`sglang` 名称匹配；`AnthropicAdapter` 在 Phase 1 仅保留协议扩展槽位，未注册时沿用 1.6 返回 `502 upstream_error`。

## Risks / Trade-offs

- **[模型在 Prompt JSON 降级模式下输出不严格遵循约定格式]** → 仅当解析结果明确包含合法 `tool_calls` 数组（且每项具备非空 `name` 与对象类型 `arguments`）时才转换为 `tool_calls`，其余情况安全回退为普通文本响应，避免误判破坏正常回复。
- **[`tool_calls` 响应中 `arguments` 为空字符串或 `{}`]** → 将空字符串归一化为 `"{}"` 后再校验，兼容部分上游对无参函数的返回习惯；对明显损坏的半截 JSON 仍严格返回 `502 upstream_error`。
- **[多条 `system` 消息合并后改变了原始消息数量，影响依赖严格位置语义的特殊模型]** → 仅对需要单条前置 `system` 的适配器（`QwenAdapter`）启用合并策略，原生 `OpenAICompatibleAdapter`（`provider="openai"`）保持原有消息角色与顺序不变。
