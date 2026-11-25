# Tasks

## 1. 配置与数据面认证缓存（api-gateway）

- [x] 1.1 在 `src/maas_gateway/core/config.py` 新增 `auth_cache_ttl_seconds`（默认 `60`）与 `auth_cache_max_size`（默认 `10000`）配置项并同步更新 `.env.example`（验证：单元测试校验默认配置与 `MAAS_AUTH_CACHE_TTL_SECONDS` / `MAAS_AUTH_CACHE_MAX_SIZE` 环境变量覆盖均生效）
- [x] 1.2 在 `src/maas_gateway/modules/gateway/schemas.py` 定义不可变 `AuthContext`，并在 `src/maas_gateway/modules/gateway/cache.py` 实现基于可注入 `Clock` 的有界 TTL 缓存 `VirtualKeyCache`（含 `key_id` 与 `tenant_id` 反向失效索引）（验证：运行 `uv run pytest tests/unit/test_gateway_auth_cache.py`，覆盖 TTL 过期、LRU 容量淘汰与 `key_id` O(1) 失效）
- [x] 1.3 在 `src/maas_gateway/modules/gateway/repository.py` 与 `service.py` 实现 `authenticate_key(raw_key)`（前缀校验、加盐哈希、缓存读取/回源联查 `virtual_keys` 与 `tenants.status`、常量时间比对、`active` 与 `expires_at` 校验），并在 `revoke_key(key_id)` 中联动缓存失效（验证：运行 `uv run pytest tests/unit/test_gateway_auth_service.py`，通过 `test_gw02_unknown_virtual_key_returns_401_without_plaintext_leak`、`test_gw03_revoked_virtual_key_invalidates_cache_immediately`、`test_gw03_expired_virtual_key_returns_401`、`test_gw03_inactive_tenant_virtual_key_returns_401`）

## 2. 数据面鉴权依赖与日志上下文绑定（api-gateway）

- [x] 2.1 在 `src/maas_gateway/api/deps.py` 实现 `authenticate_virtual_key` FastAPI 依赖，解析 `Authorization: Bearer <token>`，认证通过后向 structlog contextvars 绑定 `tenant_id` 与 `key_id`，认证失败统一抛出 HTTP `401` OpenAI 错误 `invalid_api_key`（验证：运行 `uv run pytest tests/unit/test_deps_virtual_key.py`，通过 `test_gw02_missing_or_malformed_auth_header_returns_401` 并断言日志与异常消息不含明文 Key）
- [x] 2.2 在 `src/maas_gateway/main.py` lifespan 中初始化 `VirtualKeyCache` 并注入 `GatewayService`（验证：应用启动与关闭生命周期测试确认 `GatewayService` 持有共享缓存实例）

## 3. 模型可见性过滤与 `GET /v1/models` 端点（model-registry）

- [x] 3.1 在 `src/maas_gateway/modules/registry/schemas.py` 定义 `OpenAIModelObject` 与 `OpenAIModelListResponse`，并在 `src/maas_gateway/modules/registry/service.py` 实现基于进程内只读快照的 `list_accessible_models(allowed_models, max_compliance_level)`（仅 `active`、白名单含 `"*"`、合规等级 `<=` 过滤且按 `model_id` 升序）（验证：运行 `uv run pytest tests/unit/test_registry_model_listing.py`，通过 `test_gw03_reg_s1_list_models_excludes_unauthorized_disabled_and_degraded`、`test_gw03_list_models_wildcard_and_max_compliance_level_filtering`、`test_reg_s1_list_models_returns_empty_list_when_none_accessible`）
- [x] 3.2 在 `src/maas_gateway/api/v1/models.py` 实现 `GET /v1/models` 路由并在 `src/maas_gateway/main.py` 注册，仅负责依赖注入与 OpenAI 列表 DTO 组装，不暴露 `api_base`、`api_key_ref`、`upstream_model` 等内部字段（验证：路由测试确认 `GET /v1/models` 已注册且响应 schema 符合 OpenAI 规范）

## 4. 端到端集成测试与质量门禁

- [x] 4.1 编写集成测试 `tests/integration/test_v1_models_api.py`（隔离 SQLite + 注入时钟），完整覆盖全部 Spec Scenario：`test_gw02_valid_virtual_key_authenticates_and_binds_log_context`、`test_gw02_missing_or_malformed_auth_header_returns_401`、`test_gw02_unknown_virtual_key_returns_401_without_plaintext_leak`、`test_gw03_revoked_virtual_key_invalidates_cache_immediately`、`test_gw03_expired_virtual_key_returns_401`、`test_gw03_inactive_tenant_virtual_key_returns_401`、`test_reg_s1_list_models_returns_openai_format_without_internal_fields`、`test_reg_s1_list_models_returns_empty_list_when_none_accessible`、`test_gw03_reg_s1_list_models_excludes_unauthorized_disabled_and_degraded`、`test_gw03_list_models_wildcard_and_max_compliance_level_filtering`（验证：运行 `uv run pytest tests/integration/test_v1_models_api.py` 全绿，且确认成功与错误响应均携带 `X-Maas-Trace-Id`）
- [x] 4.2 运行完整质量门禁 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest`，确认零错误、零格式问题且全部测试通过
