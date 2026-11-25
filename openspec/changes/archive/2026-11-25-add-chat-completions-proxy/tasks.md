# Tasks

## 1. 核心配置、错误层级与上游连接池基础设施

- [x] 1.1 在 `src/maas_gateway/core/config.py` 新增上游 HTTP 客户端超时与连接池配置（`upstream_connect_timeout`、`upstream_read_timeout`、`upstream_pool_timeout`、`upstream_max_connections`、`upstream_max_keepalive_connections`，对应 `MAAS_UPSTREAM_*` 环境变量）并同步更新 `.env.example`（验证：单元测试校验默认配置值与环境变量覆盖生效）
- [x] 1.2 在 `src/maas_gateway/core/errors.py` 补充对话代理与上游异常 `MaasError` 子类（`ModelNotFoundError` 404 `model_not_found`、`ModelNotAllowedError` 403 `model_not_allowed`、`ModelUnavailableError` 503 `model_unavailable`、`StreamingNotSupportedError` 400 `streaming_not_supported`、`UpstreamError` 502 `upstream_error`、`UpstreamTimeoutError` 504 `upstream_timeout`、`UpstreamBadRequestError` 400 `upstream_bad_request`），并确认 FastAPI `RequestValidationError` 统一转为 400 `invalid_request_error`（验证：单元测试 `tests/unit/test_chat_errors.py` 断言各异常的 HTTP 状态码、OpenAI 错误 `type` 与 `code`）
- [x] 1.3 在 `src/maas_gateway/main.py` 的 `lifespan` 中创建并挂载全局 `httpx.AsyncClient`（显式配置 `Timeout` 与 `Limits`），关闭时调用 `aclose()` 释放连接池（验证：集成测试验证 `create_app()` 启动与关闭生命周期中 `app.state.http_client` 正确初始化与关闭）

## 2. 可插拔 Prompt & Tool Adapter 模块实现（ADP-01）

- [x] 2.1 在 `src/maas_gateway/modules/adapters/schemas.py` 定义 OpenAI 兼容 DTO（`ChatMessage`、`ChatCompletionRequest`、`ChatChoice`、`UsageInfo`、`ChatCompletionResponse`、`UpstreamRequest`），核心字段严格类型注解且启用 `extra="allow"` 以透传标准可选参数（验证：`uv run mypy src` 通过，单元测试校验必填字段与可选参数透传）
- [x] 2.2 在 `src/maas_gateway/modules/adapters/base.py` 定义 `ChatAdapter` Protocol（`build_request` 与 `parse_response`），在 `openai_compat.py` 实现 `OpenAICompatibleAdapter`（替换 `upstream_model`、按需注入 `Authorization: Bearer <key>`、规范化响应 `model` 为 `model_id`），并在 `service.py` 实现 `AdapterService`（默认注册 `vllm`、`sglang`、`openai`、`deepseek`，预留 `anthropic` 扩展位）（验证：`uv run mypy src` 零错误）
- [x] 2.3 编写 Adapter 单元测试 `tests/unit/test_adapters_openai_compat.py`，覆盖 `test_adp01_vllm_non_streaming_chat_proxy_succeeds`（请求/响应 `model` 映射）、`test_adp01_upstream_api_key_ref_injected_and_not_leaked`（含密钥注入）、`test_adp01_empty_api_key_ref_omits_auth_header`（空密钥不发送 `Authorization` 头）与 `test_adp01_unregistered_provider_adapter_returns_502`（未注册 provider 抛出 `UpstreamError`）（验证：`uv run pytest tests/unit/test_adapters_openai_compat.py` 全绿）

## 3. 对话请求编排管道实现（GW-03 / ADP-01 / PRD §5.1）

- [x] 3.1 在 `src/maas_gateway/pipeline/chat.py` 实现 `ChatPipeline`（编排 `stream=true` 校验 → `RegistryService.get_model()` 快照查找 → `allowed_models` 授权校验 → `disabled` 状态校验 → `AdapterService` 选型与密钥解析 → 异步 `httpx.AsyncClient` 调用与 502/504/400 错误映射 → 组装 `X-Maas-Model-Used`、`X-Maas-Route-Reason`、`X-Maas-Fallback-Used` 响应头），确保热路径零查库且日志不输出明文密钥（验证：`uv run mypy src` 通过，且无跨模块导入 `repository`/`models`）
- [x] 3.2 编写管道单元测试 `tests/unit/test_chat_pipeline.py`（使用 `respx` mock 上游），覆盖 `test_prd51_chat_streaming_not_supported_returns_400`、`test_prd51_chat_unregistered_or_auto_model_returns_404`、`test_prd51_chat_disabled_model_returns_503`、`test_gw03_model_not_allowed_returns_403`、`test_gw03_wildcard_allowed_models_succeeds`、`test_adp01_upstream_5xx_or_connect_error_returns_502`、`test_adp01_upstream_timeout_returns_504`、`test_adp01_upstream_400_returns_400_without_leaking_secrets`（验证：`uv run pytest tests/unit/test_chat_pipeline.py` 全绿且拦截场景断言 `respx` 未收到任何上游请求）

## 4. 数据面 `/v1/chat/completions` 路由与端到端集成测试

- [x] 4.1 在 `src/maas_gateway/api/deps.py` 新增 `get_chat_pipeline` 依赖，在 `src/maas_gateway/api/v1/chat.py` 实现 `POST /v1/chat/completions` 路由（仅做参数解析、注入 `authenticate_virtual_key` 与 `ChatPipeline`、写入 `X-Maas-*` 响应头），并在 `main.py` 挂载路由（验证：OpenAPI schema 中可见 `POST /v1/chat/completions`，`uv run mypy src` 通过）
- [x] 4.2 编写集成测试 `tests/integration/test_chat_completions_proxy.py`（使用临时 SQLite + `respx` mock 上游），端到端覆盖全部 Spec Scenario：`test_gw03_chat_unauthenticated_returns_401`、`test_prd51_chat_invalid_request_returns_400`、`test_prd51_chat_streaming_not_supported_returns_400`、`test_prd51_chat_unregistered_or_auto_model_returns_404`、`test_prd51_chat_disabled_model_returns_503`、`test_gw03_model_not_allowed_returns_403`、`test_gw03_wildcard_allowed_models_succeeds`、`test_prd51_chat_success_returns_maas_headers`、`test_adp01_vllm_non_streaming_chat_proxy_succeeds`、`test_adp01_upstream_api_key_ref_injected_and_not_leaked`、`test_adp01_empty_api_key_ref_omits_auth_header`、`test_adp01_unregistered_provider_adapter_returns_502`、`test_adp01_upstream_5xx_or_connect_error_returns_502`、`test_adp01_upstream_timeout_returns_504`、`test_adp01_upstream_400_returns_400_without_leaking_secrets`（验证：`uv run pytest tests/integration/test_chat_completions_proxy.py` 全绿，且覆盖率达到 `AGENTS.md` §6 要求）

## 5. 质量门禁验证

- [x] 5.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过（验证：命令退出码为 0，无 lint/格式/类型错误，所有单元与集成测试全绿且覆盖率达标）
