# Tasks: add-model-admin-api

## 1. 错误类型与 Admin Master Token 鉴权依赖

- [ ] 1.1 在 `src/maas_gateway/core/errors.py` 中确认或补充控制面所需错误类（`AuthenticationError` 401、`InvalidRequestError` 400、`NotFoundError` 404、`ConflictError` 409），并确认 FastAPI `RequestValidationError` 全局转换为 OpenAI 错误格式（HTTP 400、`code="invalid_request"`）；通过单元测试验证各类异常序列化结构符合 AGENTS.md §5.5。
- [ ] 1.2 在 `src/maas_gateway/api/deps.py` 中实现 `require_admin` 依赖（从 `Settings.admin_master_token` 读取，未配置/空值时 fail-closed，使用 `hmac.compare_digest` 校验 `Authorization: Bearer <token>`，日志与异常不泄露明文 Token）与 `get_registry_service` 依赖；编写 `tests/unit/test_admin_auth.py` 覆盖 3 个鉴权场景：`test_admin_auth_missing_or_malformed_header_returns_401`、`test_admin_auth_invalid_token_returns_401_without_leak`、`test_admin_auth_unconfigured_token_returns_401`（PRD §5.2），运行 `uv run pytest tests/unit/test_admin_auth.py` 验证通过。

## 2. Registry 控制面 DTO、游标编解码与仓储 CRUD 扩展

- [ ] 2.1 在 `src/maas_gateway/modules/registry/schemas.py` 中新增控制面契约 DTO：`ModelCreateRequest`、`ModelUpdateRequest`（`extra="forbid"`，禁止修改 `model_id`）、`ModelResponse`（`Decimal` 价格序列化为精确十进制字符串、仅暴露 `api_key_ref`）、`ModelListQuery`（`limit` 1–100 默认 20、`cursor` 及 `status`/`provider`/`deployment_type`/`compliance_level` 过滤）、`ModelListResponse`（`data`/`has_more`/`next_cursor`），并实现 URL-safe Base64 游标编解码工具；编写单元测试验证非法价格/越界 `quality_tier`/非法枚举/损坏 `cursor` 与 `PATCH` 禁止字段校验，运行 `uv run pytest tests/unit/test_registry_schemas.py` 通过。
- [ ] 2.2 在 `src/maas_gateway/modules/registry/repository.py` 中扩展异步数据库访问方法：`get_by_id`、`list_paginated`（按 `model_id ASC`、条件过滤及 `limit + 1` 判定 `has_more`）、`create`、`update`、`delete`（使用注入时钟写入 UTC `created_at`/`updated_at`）；编写 `tests/integration/test_registry_repository.py` 在临时 SQLite 上验证 CRUD、排序与游标分页查询，运行 `uv run pytest tests/integration/test_registry_repository.py` 通过。

## 3. RegistryService 写操作与零重启热更新快照刷新

- [ ] 3.1 在 `src/maas_gateway/modules/registry/service.py` 中实现 `create_model`、`get_model_detail`、`list_models_paginated`、`update_model`、`delete_model`；在 `_write_lock` 保护下执行「DB 事务提交 → 原子刷新进程内只读快照」，并将主键冲突 `IntegrityError` 映射为 `ConflictError(code="model_already_exists")`，缺失记录映射为 `NotFoundError(code="model_not_found")`。
- [ ] 3.2 在 `tests/integration/test_registry_hot_reload.py` 中编写热更新与回滚保护测试：`test_reg06_hot_reload_snapshot_after_crud`（验证创建、更新、删除后无需重启，`RegistryService.get_model()`/`list_models()` 立即反映最新状态）与 `test_reg06_failed_write_preserves_active_snapshot`（验证校验失败或写异常回滚后原快照不受污染），运行 `uv run pytest tests/integration/test_registry_hot_reload.py` 通过。

## 4. Admin 模型管理路由装配与端到端集成测试

- [ ] 4.1 创建 `src/maas_gateway/api/admin/__init__.py`（统一挂载 `dependencies=[Depends(require_admin)]`）与 `src/maas_gateway/api/admin/models.py`（实现 `POST /models`、`GET /models`、`GET /models/{model_id}`、`PATCH /models/{model_id}`、`DELETE /models/{model_id}`，路由函数零业务逻辑），并在 `src/maas_gateway/main.py` 的 `create_app()` 中挂载 `/admin/v1` 路由。
- [ ] 4.2 在 `tests/integration/test_admin_models_api.py` 中编写覆盖全部 Spec Scenarios 的端到端集成测试（使用临时 SQLite 与异步测试客户端，逐一断言 HTTP 状态码、OpenAI 错误 `type`/`code`、`X-Maas-Trace-Id` 响应头及无密钥泄露）：
  - 注册：`test_reg06_create_private_4090_model_returns_201`、`test_reg06_create_duplicate_model_returns_409`、`test_reg06_create_invalid_model_payload_returns_400`
  - 列表与分页过滤：`test_reg06_list_models_cursor_pagination`、`test_reg06_list_models_filter_status_and_compliance`、`test_reg06_list_models_invalid_pagination_returns_400`
  - 详情：`test_reg06_get_model_detail_returns_200`、`test_reg06_get_missing_model_returns_404`
  - 部分更新：`test_reg06_patch_model_partial_update_returns_200`、`test_reg06_patch_missing_model_returns_404`、`test_reg06_patch_invalid_or_forbidden_fields_returns_400`
  - 删除：`test_reg06_delete_model_returns_204`、`test_reg06_delete_missing_model_returns_404`
  - 运行 `uv run pytest tests/integration/test_admin_models_api.py` 全部通过。

## 5. 全量质量检查与验收

- [ ] 5.1 运行 `uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过且整体测试覆盖率 ≥ 80%。
