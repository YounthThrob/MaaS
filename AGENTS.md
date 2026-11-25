# MaaS Gateway 工程约束（AGENTS.md）

> 本文件是本仓库的**最高优先级工程约束**，所有人类开发者与 AI Agent 在编写代码、规范和提交前 MUST 遵守。
> 产品需求以 [PRD.md](./PRD.md) 为准；能力规范以 `openspec/specs/` 为准；本文件约束「怎么写」。

---

## 1. 项目概述

企业级 7 模块 MaaS Gateway：对外提供 100% OpenAI 兼容接口，统一纳管私有 vLLM/SGLang 推理节点与外部云模型 API。

| 模块 | Capability ID | 代码包 |
| :--- | :--- | :--- |
| Model Registry | `model-registry` | `maas_gateway.modules.registry` |
| API Gateway | `api-gateway` | `maas_gateway.modules.gateway` |
| Router | `model-router` | `maas_gateway.modules.router` |
| Prompt & Tool Adapter | `prompt-tool-adapter` | `maas_gateway.modules.adapters` |
| Billing | `billing-metering` | `maas_gateway.modules.billing` |
| Safety Layer | `safety-guardrails` | `maas_gateway.modules.safety` |
| Observability | `observability-tracing` | `maas_gateway.modules.observability` |

---

## 2. 开发流程（SDD / OpenSpec）

1. **先规范，后代码**：任何功能变更 MUST 先通过 `/opsx-propose` 创建 Change（`openspec/changes/<change-id>/`），评审通过后才能 `/opsx-apply` 实现。
2. 纯重构、依赖升级、文档/错别字修复、测试补充可不建 Change，但 MUST NOT 改变对外行为。
3. Change ID 使用 kebab-case 动词开头，如 `add-virtual-key-auth`、`add-sse-streaming-proxy`。
4. 每个需求 MUST 能追溯到 PRD 编号（如 `GW-02`、`RTR-03`），Spec、任务、测试中均需引用。
5. 实现完成并全部测试通过后，执行 `/opsx-archive` 将 delta spec 合并入 `openspec/specs/`。
6. 实施顺序遵循 PRD §7：Phase 1（registry + gateway + adapter）→ Phase 2（router + billing + observability）→ Phase 3（safety + 生产化）。

---

## 3. 技术栈（锁定，变更需走 Change）

| 领域 | 选型 |
| :--- | :--- |
| 语言 | Python **3.10+**（全量类型注解） |
| 包管理 | **uv**（`pyproject.toml` + `uv.lock`，禁止 `requirements.txt` 手工维护） |
| Web 框架 | FastAPI + uvicorn |
| HTTP 客户端 | httpx（`AsyncClient`，全局复用连接池） |
| 配置/校验 | pydantic v2 + pydantic-settings + PyYAML |
| ORM / 迁移 | SQLAlchemy 2.0 async + Alembic |
| 数据库 | 开发/测试 SQLite (`aiosqlite`)；生产 PostgreSQL (`asyncpg`) |
| 缓存/限流 | 生产 Redis（Lua 原子脚本）；开发降级进程内实现 |
| 日志 | structlog（JSON 结构化） |
| 指标 | prometheus-client |
| 测试 | pytest + pytest-asyncio + respx（mock httpx）+ pytest-cov |
| 质量工具 | ruff（lint + format）+ mypy（strict） |

**禁止引入**：同步 HTTP 库（`requests`）、同步 DB 驱动、Flask/Django、LangChain 等重型编排框架。新增第三方依赖 MUST 在 Change 的 `design.md` 中说明理由。

---

## 4. 目录结构

```text
.
├── AGENTS.md / PRD.md / pyproject.toml / .env.example
├── config/
│   └── models.yaml              # 初始模型注册配置（REG-06），禁止包含明文密钥
├── migrations/                  # Alembic 迁移脚本
├── openspec/                    # 规范（specs/）与变更（changes/）
├── scripts/                     # 运维/启停脚本
├── src/maas_gateway/
│   ├── main.py                  # create_app() 应用工厂 + lifespan
│   ├── core/                    # 横切基础设施：config / db / redis / logging / errors / security / clock
│   ├── api/
│   │   ├── v1/                  # 数据面：/v1/chat/completions, /v1/models
│   │   ├── admin/               # 控制面：/admin/v1/*
│   │   └── deps.py              # FastAPI 依赖注入（鉴权、会话、上下文）
│   ├── pipeline/                # 请求生命周期编排（Gateway→Safety→Router→Adapter→Upstream→Post）
│   └── modules/<module>/
│       ├── schemas.py           # pydantic DTO（对外契约）
│       ├── models.py            # SQLAlchemy ORM 模型
│       ├── repository.py        # 数据访问（仅本模块使用）
│       ├── service.py           # 业务逻辑（模块对外唯一入口）
│       └── ...                  # 模块私有实现（如 adapters/qwen.py、safety/pii.py）
└── tests/
    ├── unit/                    # 纯逻辑，无 IO
    ├── integration/             # SQLite + respx mock 上游
    └── e2e/                     # 可选：对接真实 vLLM（默认跳过，需 MAAS_E2E=1）
```

### 分层依赖规则（MUST）

```text
api  →  pipeline  →  modules/*/service  →  modules/*/repository  →  core
```

- 上层可依赖下层，**禁止反向依赖**；`core` 不得 import 任何 `modules`/`api`。
- 模块之间 MUST 仅通过对方 `service.py` 公开接口（或 `Protocol`）交互，**禁止跨模块访问 repository / ORM 模型**。
- 路由函数（`api/`）只做参数解析、依赖注入和响应组装，**不写业务逻辑**。
- 可插拔点（Adapter、Safety Checker、Trace Exporter、RateLimiter 后端）MUST 定义 `Protocol`/ABC，并通过注册表或配置选择实现。

---

## 5. 编码规范

### 5.1 通用
- 所有函数/方法 MUST 有完整类型注解；`mypy --strict` 零错误；禁止裸 `Any`（确需时加注释说明）。
- ruff 规则见 `pyproject.toml`，提交前 `ruff check` 与 `ruff format --check` 必须通过。
- 命名：模块/函数 `snake_case`，类 `PascalCase`，常量 `UPPER_SNAKE`；枚举使用 `StrEnum` 风格（3.10 用 `str, Enum`）。
- 代码、标识符、日志字段使用英文；注释与 docstring 可用中文；面向用户的错误 `message` 使用英文（保持 OpenAI 兼容）。
- 单文件建议 ≤ 400 行，单函数建议 ≤ 50 行，超出应拆分。

### 5.2 异步与性能
- 请求路径上 **全异步**：禁止阻塞 IO（同步文件读写、`time.sleep`、同步 DB/HTTP）。CPU 密集操作（如大文本 Tokenizer）使用 `asyncio.to_thread`。
- httpx `AsyncClient` 在 lifespan 中创建并复用，MUST 配置显式超时（connect / read / pool）。
- SSE 流式 MUST 逐块转发、零缓冲；客户端断开时 MUST 取消上游流（`aclose()`），避免 GPU 浪费。
- Billing / Observability / 告警 Webhook 一律**异步旁路**（后台任务/队列），失败 MUST NOT 影响主请求。
- 网关附加开销目标：`gateway_overhead_ms` P99 < 30 ms；热路径禁止每请求查库，模型注册表与 Key 信息需缓存。

### 5.3 配置与密钥
- 所有配置通过 `core/config.py` 中的 `Settings(BaseSettings)` 读取，环境变量前缀 `MAAS_`；禁止在业务代码中直接 `os.environ`。
- 上游 API Key 仅以引用形式存储（`api_key_ref` = 环境变量名），运行时解析。
- **禁止**将任何密钥、Token、真实 `.env` 提交至 Git；新增配置项 MUST 同步更新 `.env.example`。

### 5.4 安全
- 虚拟 Key 格式 `sk-maas-<random>`，使用 `secrets` 生成；DB 仅存加盐 SHA-256 哈希 + 脱敏前缀；比较使用 `hmac.compare_digest`。
- Admin API 使用 Master Token 鉴权，与数据面 Key 体系隔离。
- 日志、Trace、异常信息中 **MUST NOT** 出现：明文虚拟 Key、上游 API Key、未脱敏 PII。日志记录 Key 时只用 `key_id` 或前缀。
- 多租户隔离：所有租户数据的查询 MUST 带 `tenant_id` 条件，在 repository 层强制。

### 5.5 错误处理
- 对外错误 MUST 采用 OpenAI 错误格式：
  ```json
  {"error": {"message": "...", "type": "invalid_request_error", "param": null, "code": "model_not_allowed"}}
  ```
- 统一使用 `core/errors.py` 中的 `MaasError` 层级（携带 `http_status`、`type`、`code`），由全局异常处理器转换；禁止在业务代码中直接 `raise HTTPException`。
- 状态码约定：401 认证失败、403 无权限/越权、402 预算不足、429 限流（带 `Retry-After`）、400 参数/安全拒绝（严格模式）、502 上游错误、504 上游超时。
- 禁止空 `except:` / `except Exception: pass`；捕获后要么转换为 `MaasError`，要么记录日志并重新抛出。

### 5.6 数据与持久化
- 所有 Schema 变更 MUST 通过 Alembic 迁移，禁止 `create_all` 用于生产。
- 金额使用 `Decimal`（DB 类型 `Numeric(18, 8)`），**禁止 float 计算金额**；默认币种 `CNY`。
- 时间统一 UTC 带时区（`datetime.now(timezone.utc)`，通过 `core/clock.py` 注入以便测试）。
- 主键使用带前缀的字符串 ID：`ten_` / `cc_` / `key_` / `led_` / `alt_` + UUID/ULID；`trace_id` 兼容 W3C traceparent 的 32 位十六进制。
- 代码 MUST 同时兼容 SQLite 与 PostgreSQL（避免方言专有语法，JSON 字段使用 SQLAlchemy `JSON` 类型）。

### 5.7 日志与可观测
- 使用 structlog，每条请求日志 MUST 绑定 `trace_id`、`tenant_id`、`key_id`（如有）。
- 指标名称、标签严格遵循 PRD OBS-04（`maas_` 前缀）；禁止使用高基数标签（如 `trace_id`、用户输入）。

---

## 6. 测试规范

- 每个 Spec 的 **Scenario MUST 至少对应一个自动化测试**，测试函数 docstring 或名称中引用需求编号，例如：
  ```python
  async def test_gw03_model_not_allowed_returns_403(): ...
  ```
- 单元测试不得访问网络/真实数据库；上游推理统一用 `respx` mock；时间用可注入时钟。
- 集成测试使用临时 SQLite（每测试隔离），Redis 相关用内存降级实现或 `fakeredis`。
- 覆盖率：整体 ≥ 80%，`gateway` / `billing` / `safety` 核心逻辑 ≥ 90%。
- 流式接口测试 MUST 覆盖：正常完成、上游中断、客户端断开取消、`usage` 缺失时估算。
- 合入前必须通过：
  ```bash
  uv run ruff check . && uv run ruff format --check . && uv run mypy src && uv run pytest
  ```

---

## 7. API 约定

- 数据面路径与字段 MUST 与 OpenAI API 保持兼容，扩展信息只通过 `X-Maas-*` 请求/响应头或明确的扩展字段传递，**不得修改标准字段语义**。
- 控制面统一前缀 `/admin/v1`，资源名使用复数 kebab-case（如 `/cost-centers`）；列表接口支持 `limit` + `cursor` 分页。
- 每个响应 MUST 携带 `X-Maas-Trace-Id`；经过路由的请求还需携带 `X-Maas-Model-Used`、`X-Maas-Route-Reason`、`X-Maas-Fallback-Used`。

---

## 8. Git 规范

- 主分支 `main` 始终可运行；功能分支命名 `feat/<change-id>`、`fix/<desc>`、`chore/<desc>`。
- 提交信息遵循 **Conventional Commits**：`feat(api-gateway): add virtual key auth (GW-02)`，scope 使用 Capability ID 或 `core`/`infra`/`spec`/`deps`。
- 一个提交只做一件事；规范变更（`openspec/`）与代码实现可同一 PR，但须在描述中关联 Change ID。

---

## 9. AI Agent 额外约束

- 开始编码前 MUST 阅读相关 `openspec/specs/<capability>/spec.md` 与当前 Change 的 `tasks.md`；规范不清晰时先提问或更新 Change，**不得自行臆造需求**。
- 不得修改与当前任务无关的文件；不得删除或弱化已有测试以使其通过。
- 不得引入第 3 节禁止的依赖，不得在代码/测试/fixtures 中写入真实密钥或真实手机号/身份证（测试数据使用明显的假数据）。
- 完成任务后运行第 6 节的质量检查命令，并在 `tasks.md` 中勾选对应任务。
