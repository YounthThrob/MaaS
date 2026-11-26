## Context
PRD `SAF-01` 与 `SAF-02` 要求在 `ChatPipeline` 中建立可插拔的 Pre-call / Post-call 安全管道，并提供内置中国常见 PII 识别器（手机号、18 位身份证号、银行卡号、邮箱、IPv4）与 `mask` / `pseudonymize` / `block` 三种动作。`tenants` 表在 Phase 1（1.4）已预留 `safety_policy` JSON 列，无需新建迁移。

## Goals / Non-Goals
- **Goals**：
  - 定义 `SafetyPolicy` Pydantic Schema、`SafetyEvent`、`SafetyCheckResult` 与 `SafetyChecker` Protocol，作为 Phase 3 全部安全能力（3.1–3.4）的统一基础。
  - 实现纯正则 + 轻量校验（如身份证长度/格式、银行卡 Luhn 校验）的 `PiiRedactor` / `PiiSafetyChecker`，无外部依赖且热路径低延迟（< 2 ms）。
  - `pseudonymize` 模式下为单次请求维护内存态 `placeholder_map`（`[PII_PHONE_1] -> 原值`），上游仅收到占位符；非流式响应与 SSE 流式分片在返回客户端前通过滑动前缀缓冲还原占位符；日志与 `request_traces` 严禁落明文 PII。
  - 提供 `/admin/v1/tenants/{tenant_id}/safety-policy` 读写接口，更新后立即失效该租户关联的 Auth 缓存或 `SafetyService` 策略缓存。
- **Non-Goals**：
  - 提示注入检测（留给 3.2）、内容安全敏感词/外部 Hook（留给 3.3）、复杂分级拒答模板与 HTTP 200/400 模式切换（留给 3.4；本 Change 在 `block` 时先抛出标准 400 `SafetyViolationError`）。

## Decisions
1. **可插拔检查器协议**：
   - `SafetyChecker(Protocol)` 定义 `name: str`、`check_input(messages, policy, context) -> CheckerOutput` 与 `check_output(text, policy, context) -> CheckerOutput`。
   - `SafetyService` 持有有序的 `checkers: list[SafetyChecker]`，对外暴露 `run_pre_call(messages, policy)` 与 `run_post_call(text, policy, pii_map)` 及流式还原器 `create_stream_restorer(pii_map)`。
2. **PII 识别规则**：
   - `PHONE`：中国大陆 11 位手机号 `(?<!\d)1[3-9]\d{9}(?!\d)`，掩码为 `138****5678`。
   - `ID_CARD`：18 位居民身份证号 `(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)`，掩码保留前 3 后 4 位。
   - `BANK_CARD`：16–19 位数字且通过 Luhn 校验，掩码保留后 4 位。
   - `EMAIL`：标准邮箱格式，掩码保留首字符与域名。
   - `IPV4`：合法 IPv4 地址（0–255），掩码为 `x.x.*.*`。
3. **流式占位符还原**：
   - `StreamPiiRestorer` 仅在检测到 `[` 可能是 `[PII_...]` 前缀时暂存极短尾部（最多 32 字符），非占位符文本零缓冲立即透传；流结束 `flush()` 输出剩余字符。
4. **策略读取与缓存**：
   - `AuthContext` 新增 `safety_policy: dict[str, Any]`（来自 `tenants.safety_policy` JOIN 查询，复用既有 Auth 缓存，热路径零额外查库）；`PUT /admin/v1/tenants/{tenant_id}/safety-policy` 更新 DB 后清空 `GatewayService` Auth 缓存确保立即生效。

## Risks / Trade-offs
- 正则识别存在极少数误报（如 16 位订单号恰好满足 Luhn 校验）；通过支持租户在 `SafetyPolicy.pii_types` 中按需启用/关闭特定 PII 类型缓解。
