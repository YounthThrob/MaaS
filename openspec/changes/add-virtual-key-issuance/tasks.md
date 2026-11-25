# Tasks

## 1. 安全工具与数据模型迁移（GW-01, GW-02）

- [ ] 1.1 在 `src/maas_gateway/core/security.py` 实现虚拟 Key 生成（`sk-maas-<32位hex>`）、加盐 SHA-256 哈希、脱敏前缀生成（`sk-maas-<4位hex>...`）与常量时间 Token 比对工具，并确认 `core/config.py` 暴露 `admin_master_token` 与 `key_hash_salt`（验证：模块可导入且 `mypy src` 无错误）
- [ ] 1.2 编写 `tests/unit/test_security.py` 单元测试，验证 Key 格式与熵值、相同明文加盐哈希一致、不同盐哈希不同、脱敏前缀不含完整明文（验证：`uv run pytest tests/unit/test_security.py` 通过）
- [ ] 1.3 在 `src/maas_gateway/modules/gateway/models.py` 定义 `TenantORM`、`CostCenterORM`、`VirtualKeyORM`（金额使用 `Numeric(18, 8)`，时间 UTC aware，含全部索引与外键）并编写 Alembic 迁移脚本 `migrations/versions/<rev>_add_tenant_cost_center_virtual_key.py`（验证：在临时 SQLite 上运行 `uv run alembic upgrade head && uv run alembic downgrade -1 && uv run alembic upgrade head` 成功）

## 2. 租户与成本中心服务及控制面 API（GW-01）

- [ ] 2.1 在 `src/maas_gateway/modules/gateway/schemas.py`、`repository.py` 与 `service.py` 实现租户与成本中心的 Pydantic DTO、键集游标分页（`limit` + `cursor`）、`ten_`/`cc_` 前缀 ID 生成与 Repository 层 `tenant_id` 隔离查询（验证：类型检查通过且无跨层反向依赖）
- [ ] 2.2 在 `src/maas_gateway/api/deps.py` 复用或按共享约定提供 `require_admin`（`Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN>`，`hmac.compare_digest` 校验，失败抛出 401 `invalid_api_key`）与 `get_gateway_service`，并在 `api/admin/tenants.py`、`api/admin/cost_centers.py` 及 `main.py` 注册 `POST/GET /admin/v1/tenants` 与 `POST/GET /admin/v1/cost-centers`（验证：OpenAPI Schema 包含全部端点且响应头带 `X-Maas-Trace-Id`）
- [ ] 2.3 编写 `tests/integration/test_admin_tenants_cost_centers.py`，覆盖 `test_gw01_create_and_list_tenants`、`test_gw01_create_cost_center_and_isolate_by_tenant`、`test_gw01_create_cost_center_missing_tenant_returns_404`、`test_gw01_admin_endpoints_reject_missing_or_invalid_token`（验证：`uv run pytest tests/integration/test_admin_tenants_cost_centers.py` 全部通过）

## 3. 虚拟 Key 签发、权限校验与脱敏查询（GW-02, GW-03）

- [ ] 3.1 在 `src/maas_gateway/modules/gateway/schemas.py`、`repository.py` 与 `service.py` 实现虚拟 Key 签发（校验租户与成本中心归属、校验 `allowed_models`/`rpm_limit`/`tpm_limit`/`expires_at`、默认继承租户 `default_compliance_level`、仅存加盐哈希与脱敏前缀、仅在创建响应返回一次明文）、脱敏分页查询以及供 1.5 复用的 `get_key_by_hash` 方法（验证：单元/类型检查通过且日志仅记录 `key_id`/`key_prefix`）
- [ ] 3.2 在 `src/maas_gateway/api/admin/keys.py` 实现并注册 `POST /admin/v1/keys` 与 `GET /admin/v1/keys`（强制 `require_admin`，错误返回 OpenAI 格式 `cost_center_not_found` / `cost_center_tenant_mismatch` / `invalid_key_config`）（验证：路由注册成功且响应不含 `key_hash`）
- [ ] 3.3 编写 `tests/integration/test_admin_keys_issuance.py`，覆盖 `test_gw02_issue_virtual_key_hashes_secret_and_masks_on_list`（同时断言数据库与捕获日志中无明文 Key）、`test_gw02_issue_key_rejects_missing_or_cross_tenant_cost_center`、`test_gw03_issue_key_with_full_permissions_and_limits`、`test_gw03_issue_key_rejects_invalid_config_and_past_expiry`（验证：`uv run pytest tests/integration/test_admin_keys_issuance.py` 全部通过）

## 4. 虚拟 Key 吊销生命周期与全量质量检查（GW-03）

- [ ] 4.1 在 `GatewayRepository`、`GatewayService`（预留可选 `on_key_revoked` 回调钩子）与 `src/maas_gateway/api/admin/keys.py` 实现 `POST /admin/v1/keys/{key_id}/revoke`（幂等置为 `revoked`，不存在返回 404 `key_not_found`）（验证：接口返回 200/404 符合 Spec）
- [ ] 4.2 在 `tests/integration/test_admin_keys_issuance.py` 补充吊销测试 `test_gw03_revoke_active_key_updates_status`、`test_gw03_revoke_already_revoked_key_is_idempotent`、`test_gw03_revoke_missing_key_returns_404` 以及 `GatewayService.get_key_by_hash` 查询测试（验证：`uv run pytest tests/integration/test_admin_keys_issuance.py` 全部通过）
- [ ] 4.3 运行完整代码质量与测试检查：`uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest` 全部通过，且 `gateway` 模块覆盖率 ≥ 90%
