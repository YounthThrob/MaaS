# Design

## Context

本 Change（路线图 1.10）建立在 1.6（`add-chat-completions-proxy`）已提供的对话编排管道 `pipeline/chat.py` 与可插拔适配器层 `modules/adapters/`（`ChatAdapter` Protocol、`OpenAICompatibleAdapter`、`AdapterService`）之上，补充 `ADP-04` 要求的 Structured Outputs（`response_format`）适配能力。动机与范围见 [proposal.md](./proposal.md)，外部可观察行为见 [specs/prompt-tool-adapter/spec.md](./specs/prompt-tool-adapter/spec.md)。

核心工程约束（来自 `AGENTS.md` 与 `openspec/roadmap.md`）：
- **Adapter 扩展边界**：遵循共享设计约定第 10 条，核心扩展集中在 `modules/adapters/` 内，不改变 `pipeline/chat.py` 的对外行为；能力不支持时返回 `400 invalid_request_error`（`code="response_format_not_supported"`）。
- **分层依赖**：`api → pipeline → modules/*/service → modules/*/repository → core`，禁止跨模块访问 ORM/repository，禁止引入第三方禁止依赖。
- **类型与质量**：全量类型注解，`mypy --strict` 零错误；零阻塞 IO；热路径零数据库查询，`gateway_overhead_ms` P99 < 30 ms。
- **与其他 Adapter 变更正交**：必须与 1.7（SSE 流式）及 1.9（Qwen Prompt & Tool Calling 适配）无冲突共存。

## Goals / Non-Goals

**Goals:**
- 在 `modules/adapters/schemas.py` 中为 `response_format` 建立严格且 OpenAI 兼容的 Pydantic v2 判别联合类型模型，使非法 `response_format` 在请求入口即被拦截并返回 `400 invalid_request_error`。
- 在 `modules/adapters/structured_output.py` 中集中实现能力前置校验、上游 Guided Decoding / JSON Schema 参数适配（覆盖 `vllm` / `sglang` / `openai` / `deepseek`）及非流式可选输出 JSON 合法性校验，供 `OpenAICompatibleAdapter`（以及 1.9 继承自它的 `QwenAdapter`）复用。
- 通过 `core/config.py` 提供可控开关，支持在不改代码的情况下切换 vLLM Guided Decoding 模式与非流式输出 JSON 校验。

**Non-Goals:**
- 不在流式（SSE）响应路径上缓冲分片以执行 JSON 校验（避免破坏 `ADP-06` 零缓冲特性）。
- 不引入 `jsonschema` 等第三方 Schema 校验库，也不实现 JSON Schema Draft-2020-12 完整递归校验或非法 JSON 自动修复/重试。
- 不修改 Router 选型策略或模型注册表数据库结构。

## Architecture & Code Placement

### 目录与文件落位（`src/maas_gateway/`）

```text
src/maas_gateway/
├── main.py                                      # 修改：读取 Settings 中的结构化输出配置并传入 AdapterService
├── core/
│   ├── config.py                                # 修改：新增 MAAS_ADAPTER_VALIDATE_STRUCTURED_OUTPUT 与 MAAS_ADAPTER_VLLM_GUIDED_DECODING_MODE
│   └── errors.py                                # 修改：新增 ResponseFormatNotSupportedError(400) 与 InvalidStructuredOutputError(502)
├── pipeline/
│   └── chat.py                                  # 最小修改：调用 adapter.parse_response(raw_body, model, request=request) 透传请求引用，不改变管道对外行为
└── modules/
    └── adapters/
        ├── schemas.py                           # 修改：新增 ResponseFormat 判别联合类型，并挂载到 ChatCompletionRequest.response_format
        ├── structured_output.py                 # 新增：能力校验、上游 payload 适配（response_format / vLLM guided_json）、非流式响应 JSON 校验
        ├── base.py                              # 修改：ChatAdapter.parse_response 增加向后兼容可选关键字参数 request: ChatCompletionRequest | None = None
        ├── openai_compat.py                     # 修改：注入 StructuredOutputConfig，在 build_request 与 parse_response 中调用 structured_output 逻辑
        └── service.py                           # 修改：支持注入 StructuredOutputConfig 并装配默认适配器
```

同时更新 `.env.example`，补充两个新增配置项示例与注释。

### 适配器内部数据流

```text
ChatCompletionRequest (含可选 response_format，已由 Pydantic 校验格式)
  │
  ▼ adapter.build_request(request, model, api_key)
  ├─ 1. structured_output.validate_model_supports_response_format(request.response_format, model)
  │       └─ type in ("json_object", "json_schema") 且 not model.capabilities.json_schema
  │            → raise ResponseFormatNotSupportedError (400, code="response_format_not_supported")
  ├─ 2. 构造标准上游 payload（model → upstream_model 等，复用 1.6 逻辑）
  └─ 3. structured_output.adapt_response_format_payload(payload, request.response_format, model.provider, config.vllm_guided_decoding_mode)
          ├─ provider == "vllm" 且 mode == "guided_json" 且 type == "json_schema":
          │    移除 payload["response_format"]，写入 payload["guided_json"] = json_schema.schema
          └─ 其余情况:
               保留规范化后的 OpenAI payload["response_format"]（使用 by_alias=True, exclude_none=True）
  │
  ▼ httpx.AsyncClient.post(...)  (非流式调用上游)
  │
  ▼ adapter.parse_response(raw_body, model, request=request)
  ├─ 1. 规范化 ChatCompletionResponse（复用 1.6 逻辑）
  └─ 2. 若 config.validate_output 为 True 且 request 存在且 request.response_format 为 json_object / json_schema:
          └─ structured_output.validate_structured_output_response(response, request.response_format)
               ├─ 跳过 finish_reason == "tool_calls" 或 message.refusal 非空的 choice
               ├─ json.loads(content) 校验语法合法性
               ├─ 若为 json_object 或 json_schema.schema.get("type") == "object"，校验解析结果 isinstance(..., dict)
               └─ 任一失败 → raise InvalidStructuredOutputError (502, code="invalid_structured_output")
```

### 数据库 Schema 与迁移

本 Change **不涉及任何数据库表新增或字段变更**，无需新增 Alembic 迁移脚本：
- 模型能力标记 `capabilities.json_schema` 已在 1.2（`add-model-registry-config-sync`）中定义于 `model_registry.capabilities` JSON 字段，并随进程内只读快照暴露给热路径。

## Decisions

### Decision 1: 使用 Pydantic v2 判别联合类型校验 `response_format`
- **决策**：在 `modules/adapters/schemas.py` 中定义三个强类型子模型：
  - `TextResponseFormat(type: Literal["text"])`
  - `JsonObjectResponseFormat(type: Literal["json_object"])`
  - `JsonSchemaSpec(name: str = Field(min_length=1), schema_: dict[str, object] = Field(alias="schema"), description: str | None = None, strict: bool | None = None)`（配置 `ConfigDict(populate_by_name=True)`）及 `JsonSchemaResponseFormat(type: Literal["json_schema"], json_schema: JsonSchemaSpec)`
  并通过 `Annotated[TextResponseFormat | JsonObjectResponseFormat | JsonSchemaResponseFormat, Field(discriminator="type")]` 声明 `ChatCompletionRequest.response_format: ResponseFormat | None = None`。
- **理由**：
  1. 在 FastAPI 请求解析阶段即完成结构校验，非法 `response_format` 由 1.1/1.6 统一的 `RequestValidationError` 处理器转为 `400 invalid_request_error`，无需在适配器内重复手写多层 `isinstance` 判断。
  2. 使用 `schema_` + `alias="schema"` 避免遮蔽 Pydantic `BaseModel` 保留属性名，并配合 `model_dump(by_alias=True, exclude_none=True)` 精确还原 OpenAI 请求体字段名 `"schema"`，满足 `mypy --strict`。
- **备选方案**：将 `response_format` 声明为 `dict[str, Any] | None` 并在 `build_request` 中手工校验。放弃原因：引入裸 `Any` 违反 `AGENTS.md` §5.1，且错误定位不如 Pydantic 判别联合清晰。

### Decision 2: `capabilities.json_schema` 同时作为 `json_object` 与 `json_schema` 的能力门禁
- **决策**：当 `response_format.type` 为 `json_object` 或 `json_schema` 时，均要求 `model.capabilities.json_schema is True`，否则抛出 `ResponseFormatNotSupportedError`（HTTP `400`，`error.type="invalid_request_error"`，`error.code="response_format_not_supported"`）；`type="text"` 视为普通文本，直接放行。
- **理由**：PRD `REG-02` 能力矩阵仅定义单一 `json_schema` 布尔位代表模型结构化输出能力（无独立 `json_object` 位），统一检查可保证模型元数据与拦截行为一致，且完全契合 `openspec/roadmap.md` 共享约定第 10 条。
- **备选方案**：仅对 `json_schema` 检查能力、`json_object` 默认放行。放弃原因：许多不支持结构化输出的模型同样会在 `response_format={"type":"json_object"}` 时被上游拒绝或产出自由文本，提前在网关拦截可避免无效上游调用。

### Decision 3: vLLM Guided Decoding 默认透传标准 `response_format`，提供 `guided_json` 兼容开关
- **决策**：默认模式（`MAAS_ADAPTER_VLLM_GUIDED_DECODING_MODE=response_format`）下，对 `vllm`、`sglang`、`openai`、`deepseek` 均透传规范化的 OpenAI `response_format` 字段；当部署环境使用旧版 vLLM（仅支持顶层 `guided_json` 参数）时，可将配置切换为 `guided_json`，此时对 `provider == "vllm"` 且 `type == "json_schema"` 的请求自动移除 `response_format` 并写入顶层 `guided_json: <schema>`（`json_object` 保持 `response_format: {"type": "json_object"}`）。
- **理由**：现代 vLLM（v0.6+ OpenAI-Compatible Server）原生支持 `response_format.json_schema` 并自动调用底层 Guided Decoding 后端（xgrammar/outlines），默认透传符合 OpenAI 生态标准且支持 `strict`/`name` 元数据；同时提供 `guided_json` 兼容模式可覆盖旧版私有部署，兼顾 PRD `ADP-04` 要求。
- **备选方案**：对 `vllm` 强制同时发送 `response_format` 和 `guided_json`。放弃原因：部分 vLLM 版本在两个参数同时存在时会报参数冲突 `400`。

### Decision 4: 非流式输出 JSON 合法性校验边界与错误码映射
- **决策**：
  - 通过 `MAAS_ADAPTER_VALIDATE_STRUCTURED_OUTPUT`（默认 `false`）控制是否启用非流式输出 JSON 校验。
  - 启用时，仅对 `response_format.type in ("json_object", "json_schema")` 的非流式响应逐条检查 `choices`：若 `choice.finish_reason == "tool_calls"` 或 `choice.message.refusal` 非空则跳过该条；否则要求 `content` 为非空字符串且能被标准库 `json.loads` 成功解析；若为 `json_object` 或 `json_schema.schema.get("type") == "object"`，还要求解析结果为 `dict`。
  - 校验失败抛出 `InvalidStructuredOutputError`（HTTP `502 Bad Gateway`，`error.type="api_error"`，`error.code="invalid_structured_output"`），记录结构化告警日志（绑定 `trace_id`、`model_id`，严禁记录未脱敏用户/模型原文内容）。
- **理由**：不引入第三方依赖，零外部库风险；将上游模型未产出合法 JSON 归类为 `502` 上游故障而非 `400` 客户端错误，语义准确且便于 Phase 2 接入 Fallback；跳过 `tool_calls` 与 `refusal` 避免误杀 OpenAI 规范允许的非 JSON 返回路径；不静默剥离 Markdown 代码块（如 ```` ```json ````），保持响应透明可预期。
- **备选方案**：引入 `jsonschema` 库校验全部 Schema 关键字或自动重试。放弃原因：引入新依赖且增加显著 CPU 开销与不可控尾延迟，超出 Phase 1 范围。

### Decision 5: `ChatAdapter.parse_response` 向后兼容签名扩展
- **决策**：在 `modules/adapters/base.py` 中将 `parse_response` 签名扩展为 `parse_response(self, raw_body: dict[str, object], model: ModelRecord, *, request: ChatCompletionRequest | None = None) -> ChatCompletionResponse`，并在 `pipeline/chat.py` 调用处传入 `request=request`。
- **理由**：默认参数 `request=None` 保证 1.6 已有单元测试与自定义适配器实现 100% 向后兼容，同时避免为了传递 `response_format` 而在 `Adapter` 实例上引入请求级可变状态（保持适配器无状态、协程安全）。
- **备选方案**：在 `pipeline/chat.py` 中直接编写输出 JSON 校验逻辑。放弃原因：违反 `openspec/roadmap.md` 第 10 条「Adapter 扩展只在 `modules/adapters/` 内完成」的职责边界。

## Hot-Path Performance & Caching

- **零数据库查询**：`capabilities.json_schema` 直接从 1.2 维护的 `RegistryService` 进程内只读快照获取（`O(1)` 内存读取）。
- **请求侧开销**：Pydantic v2 Rust 核心（`pydantic-core`）判别联合校验与 `adapt_response_format_payload` 浅拷贝/键替换，单请求耗时预计 `< 0.2 ms`。
- **响应侧开销**：默认关闭时零额外开销；开启校验时仅调用 CPython C 扩展 `json.loads`，常规结构化输出（1–50 KB）耗时 `< 0.5 ms`，对 `gateway_overhead_ms` P99 < 30 ms 目标几乎无影响。
- **流式零影响**：流式（1.7）路径仅复用 `build_request` 完成参数校验与适配，不经过 `parse_response` 的 JSON 校验逻辑，严格保持 SSE 逐块零缓冲转发。

## Assumptions

1. **前置依赖就绪**：Change 1.6（`add-chat-completions-proxy`）的 `ChatPipeline`、`ChatAdapter`、`OpenAICompatibleAdapter`、`AdapterService` 及 1.2 的 `capabilities.json_schema` 布尔字段已按 `openspec/roadmap.md` 共享设计约定实现。
2. **能力标记复用**：模型 `capabilities.json_schema=false` 同时拦截 `type="json_schema"` 与 `type="json_object"`，`type="text"` 不受该标记限制。
3. **vLLM 默认协议**：目标私有部署（RTX 4090 `vLLM`）默认支持 OpenAI 兼容的 `response_format` 触发 Guided Decoding，旧版部署通过 `MAAS_ADAPTER_VLLM_GUIDED_DECODING_MODE=guided_json` 兼容。
4. **输出校验策略**：非流式输出 JSON 合法性校验默认关闭（`MAAS_ADAPTER_VALIDATE_STRUCTURED_OUTPUT=false`），开启时使用标准库 `json.loads` 验证语法合法性与根对象类型，不改写原始 `content`。
5. **错误语义与流式边界**：上游输出未通过 JSON 校验映射为 HTTP `502`（`invalid_structured_output`）；流式请求仅做请求侧 `response_format` 适配，不缓冲响应分片执行校验。

## Risks / Trade-offs

- **[vLLM 版本差异导致 `response_format` 行为不一致]** → 通过 `MAAS_ADAPTER_VLLM_GUIDED_DECODING_MODE` 在 `response_format` 与 `guided_json` 间可配置切换，并在集成测试中覆盖两种模式。
- **[开启输出 JSON 校验时，部分云模型在 `json_object` 下偶发包裹 Markdown 代码块导致 `502`]** → 默认关闭校验以保证最大兼容性；开启后遵循严格 OpenAI 契约返回 `502 invalid_structured_output`，并在日志中记录错误类型与 `model_id`（不记录明文内容）便于排查。
- **[1.9 新增 `QwenAdapter` 时需复用结构化输出逻辑]** → 将结构化输出校验与适配独立封装在 `modules/adapters/structured_output.py` 纯函数模块中，无论 `QwenAdapter` 继承 `OpenAICompatibleAdapter` 还是独立组合均可零重复复用。
- **[日志泄露用户/模型业务数据]** → 校验失败日志仅记录 `trace_id`、`model_id`、`response_format_type` 与解析错误原因摘要，严禁打印 `choices[].message.content` 原文。
