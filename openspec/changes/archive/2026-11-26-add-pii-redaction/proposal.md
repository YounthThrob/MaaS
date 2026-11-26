# Change: 租户管理员可以开启 PII 脱敏策略，从而确保敏感信息不以明文流出到上游或日志

## Why
企业内部业务在调用云端或共享推理模型时，用户输入中经常包含手机号、身份证号、银行卡号、邮箱或内网 IP 等个人敏感信息（PII）。如果没有统一的网关层 PII 识别与脱敏防线，敏感数据会直接泄露给外部模型厂商或残留在日志与 Trace 中（PRD `SAF-01`、`SAF-02`）。

## What Changes
- 新建 `safety-guardrails` 能力规范与 `maas_gateway.modules.safety` 模块，建立可插拔的 Pre-call（输入检查）与 Post-call（输出检查）安全管道框架（`SafetyChecker` Protocol 与 `SafetyService`）。
- 新增租户级安全策略管理端点：`GET /admin/v1/tenants/{tenant_id}/safety-policy` 与 `PUT /admin/v1/tenants/{tenant_id}/safety-policy`，持久化至 `tenants.safety_policy` JSON 字段并在热路径缓存。
- 实现内置中国常见 PII 识别器（大陆手机号、18 位身份证号、银行卡号、电子邮箱、IPv4 地址），支持 `mask`（单向掩码）、`pseudonymize`（可逆占位符 `[PII_<TYPE>_<N>]`，响应前还原且日志/Trace 严禁明文）与 `block`（直接阻断）三种动作。
- 将 Pre-call 与 Post-call 安全钩子接入 `ChatPipeline`（支持非流式与 SSE 流式），并将安全事件写入 `ObservabilityService` 的 `safety_events` 与 `maas_safety_blocks_total` 指标。

## Impact
- Affected specs: `safety-guardrails`（新建）、`api-gateway`（`AuthContext` 携带租户安全策略快照）
- Affected code:
  - `src/maas_gateway/modules/safety/{__init__,base,schemas,pii,service}.py`（新增）
  - `src/maas_gateway/api/admin/tenants.py`（新增 `GET/PUT /admin/v1/tenants/{tenant_id}/safety-policy`）
  - `src/maas_gateway/modules/gateway/{schemas,repository,service}.py`（同步租户 `safety_policy` 至 `AuthContext` 与缓存失效）
  - `src/maas_gateway/pipeline/chat.py` & `src/maas_gateway/main.py`
  - `tests/unit/test_pii_redaction.py` & `tests/integration/test_pii_redaction_api.py`
