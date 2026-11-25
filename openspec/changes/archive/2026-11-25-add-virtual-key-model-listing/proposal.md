# Proposal: 业务开发者可以用虚拟 Key 调用 `GET /v1/models`，从而只看到自己有权使用且可用的模型

## Why

在完成模型注册表配置同步（1.2）与虚拟 Key 签发/吊销（1.4）后，业务开发者仍无法在数据面使用虚拟 Key 完成身份认证并发现自己可用的模型列表。作为 **Phase 1（最小闭环网关 MVP，路线图 1.5）** 的关键衔接能力，本变更面向**业务开发者**建立数据面虚拟 Key 认证机制与 OpenAI 兼容的 `GET /v1/models` 接口，使其使用标准 OpenAI SDK 或客户端即可零改造查询自身有权访问且状态可用的模型，同时为后续 `POST /v1/chat/completions`（1.6）等数据面接口提供低延迟、可复用的 `AuthContext` 鉴权基础。

关联 PRD 需求编号：**GW-02**、**GW-03**、**REG 场景 1**（以及 PRD §5.1 数据面 API 契约）。
前置依赖：`1.2 add-model-registry-config-sync`、`1.4 add-virtual-key-issuance`（均假定已实现）。

## What Changes

- **数据面虚拟 Key 认证与上下文构建**：新增数据面鉴权依赖 `authenticate_virtual_key`，从 `Authorization: Bearer <key>` 解析虚拟 Key，经加盐 SHA-256 哈希与常量时间比对校验凭证有效性（存在性、状态 `active`、未过期、所属租户未停用），返回标准 `AuthContext`；缺失、格式非法、不存在、已吊销或已过期均返回 HTTP `401` 与 OpenAI 错误码 `invalid_api_key`。
- **虚拟 Key 进程内 TTL 缓存与吊销失效**：在 Gateway 层引入进程内 TTL 缓存避免热路径每请求查库；在虚拟 Key 吊销流程中联动主动失效对应缓存条目，确保吊销即时生效。
- **结构化日志上下文绑定与脱敏**：数据面鉴权成功后自动将 `tenant_id` 与 `key_id` 绑定到当前请求的 `structlog` 上下文，确保日志与错误响应绝不输出明文虚拟 Key。
- **OpenAI 兼容 `GET /v1/models` 端点**：新增数据面接口 `GET /v1/models`，从 Model Registry 进程内只读快照读取模型，并按 `AuthContext` 的 `allowed_models` 白名单（支持 `"*"`）、`max_compliance_level` 合规等级以及模型健康状态（仅 `active`）进行过滤，返回符合 OpenAI 规范的模型列表，不暴露上游地址、密钥引用等内部字段。

## Capabilities

### New Capabilities

- `api-gateway`: 数据面虚拟 Key 认证流程、凭证状态/过期校验、进程内 TTL 缓存与吊销失效，以及 `AuthContext` 构建与安全日志绑定（GW-02、GW-03）。
- `model-registry`: 面向数据面调用方的 `GET /v1/models` 租户权限/合规/可用状态过滤与 OpenAI 兼容列表响应（GW-03、REG 场景 1）。

### Modified Capabilities

无（当前 `openspec/specs/` 尚无已归档规范，全部以新增规范增量交付）。

## Out of Scope

- 不实现 `POST /v1/chat/completions` 对话转发、显式模型越权 `403` 拦截或 SSE 流式代理（归属 1.6、1.7）。
- 不实现虚拟 Key 的 RPM/TPM 限流 `429` 拦截或预算不足 `402` 阻断（归属 1.8 与 Phase 2 的 2.5）。
- 不实现模型后台周期健康检查与自动熔断为 `degraded`（归属 1.11；本变更仅按注册表现有 `health_status` 过滤）。
- 不实现虚拟 Key 签发、吊销的 Admin API 及相关数据库建表（由 1.4 负责；本变更仅在吊销路径挂接缓存失效）。
- 不实现多实例共享的 Redis 认证缓存（Phase 1 仅提供进程内 TTL 缓存，多实例生产化归属 Phase 3）。
- 遵守 PRD §1.3 非目标：不涉及管理后台前端 UI、推理引擎自研、在线支付或模型微调。

## Impact

- **对外 API 变更**：
  - 新增数据面端点 `GET /v1/models`（要求 `Authorization: Bearer sk-maas-...`，返回 HTTP `200`、OpenAI `{"object": "list", "data": [...]}` 响应体及 `X-Maas-Trace-Id` 响应头）。
  - 确立数据面认证失败响应契约：HTTP `401 Unauthorized`，OpenAI 错误体 `{"error": {"message": "...", "type": "authentication_error", "param": null, "code": "invalid_api_key"}}`，携带 `X-Maas-Trace-Id`。
- **数据库 Schema 变更**：无新增表、无字段变更、无 Alembic 迁移（复用 1.2 的 `model_registry` 表与 1.4 的 `tenants` / `cost_centers` / `virtual_keys` 表）。
- **新增第三方依赖**：无（复用项目已锁定的 FastAPI、pydantic v2、SQLAlchemy 2.0 async、structlog）。
- **配置项变更**：在 `core/config.py` 新增 `MAAS_AUTH_CACHE_TTL_SECONDS`（默认 `60`）与 `MAAS_AUTH_CACHE_MAX_SIZE`（默认 `10000`），并同步更新 `.env.example`。
- **受影响代码路径**：`src/maas_gateway/core/config.py`、`src/maas_gateway/modules/gateway/`、`src/maas_gateway/modules/registry/`、`src/maas_gateway/api/deps.py`、`src/maas_gateway/api/v1/models.py`、`src/maas_gateway/main.py`。
