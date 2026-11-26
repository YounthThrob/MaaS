## 1. Safety 模块骨架与策略 Schema（SAF-01）
- [ ] 1.1 在 `src/maas_gateway/core/errors.py` 新增 `SafetyViolationError`（HTTP `400`，`type="invalid_request_error"`，`code="safety_policy_violation"`）。
- [ ] 1.2 新建 `src/maas_gateway/modules/safety/`（`schemas.py`、`base.py`、`service.py`、`__init__.py`），定义 `SafetyPolicy`、`SafetyEvent`、`PreCallResult`、`PostCallResult` 与 `SafetyChecker` Protocol。

## 2. PII 识别与脱敏实现（SAF-02）
- [ ] 2.1 新建 `src/maas_gateway/modules/safety/pii.py`，实现手机号、18 位身份证号、银行卡号（Luhn）、邮箱、IPv4 识别器，支持 `mask`、`pseudonymize`、`block` 三种动作及 `StreamPiiRestorer`。
- [ ] 2.2 在 `SafetyService` 中集成 `PiiSafetyChecker`，确保安全事件仅记录脱敏类型与数量，严禁包含明文 PII。

## 3. 租户安全策略 API 与管线接入
- [ ] 3.1 在 `src/maas_gateway/modules/gateway/`（`schemas.py`、`repository.py`、`service.py`）将 `tenants.safety_policy` 载入 `AuthContext`，并在更新策略时失效 Auth 缓存。
- [ ] 3.2 在 `src/maas_gateway/api/admin/tenants.py` 新增 `GET /admin/v1/tenants/{tenant_id}/safety-policy` 与 `PUT /admin/v1/tenants/{tenant_id}/safety-policy`。
- [ ] 3.3 在 `src/maas_gateway/pipeline/chat.py` 与 `src/maas_gateway/main.py` 接入 `SafetyService` Pre-call / Post-call 钩子（非流式与 SSE 流式），并上报 `safety_events` 至 `ObservabilityService`。

## 4. 测试与验证
- [ ] 4.1 新增单元测试 `tests/unit/test_pii_redaction.py`（覆盖 5 类 PII 识别、`mask`/`pseudonymize`/`block`、流式跨 chunk 占位符还原与无明文泄露）。
- [ ] 4.2 新增集成测试 `tests/integration/test_pii_redaction_api.py`（覆盖 Admin 策略读写、非流式与 SSE 可逆脱敏、`block` 返回 400 且不调上游、Trace 脱敏记录与指标递增）。
- [ ] 4.3 运行 `ruff check`、`ruff format --check`、`mypy src` 与全量 `pytest`，确保全部通过且覆盖率达标。
