# MaaS Gateway

**企业级多模型接入与治理网关（Model-as-a-Service Gateway）** —— 对外提供 100% OpenAI 兼容接口，统一纳管私有 GPU 推理节点（vLLM / SGLang）与外部云模型 API（DeepSeek / OpenAI / 智谱等），内置多租户鉴权、智能路由与合规降级、Prompt/Tool 适配、精确计量计费、双阶段安全护栏、全链路观测以及可视化企业管理控制台。

![MaaS Gateway 控制台总览](docs/images/console-overview.png)

---

## 控制台界面预览

| 企业管理后台登录 | 模型注册中心 |
| :---: | :---: |
| ![登录页](docs/images/console-login.png) | ![模型中心](docs/images/console-models.png) |
| **用量与账单预算** | **双阶段安全护栏策略** |
| ![用量与账单](docs/images/console-billing.png) | ![安全策略](docs/images/console-safety.png) |

---

## 核心特性

- **100% OpenAI 协议兼容**：无缝对接 OpenAI SDK、LangChain、Cursor、Dify 等客户端，支持流式 SSE（零缓冲逐块转发 + 客户端断开自动取消上游）与非流式调用。
- **7 大企业级治理模块**：模型注册表、API 网关（虚拟 Key / 滑动窗口限流）、智能路由（硬过滤 + 合规边界 + 加权打分 + 自动 Fallback）、Prompt & Tool 适配、Decimal 精确计费与预算硬限流、双阶段安全护栏（PII 脱敏 / 提示注入拦截 / 敏感词审核 / 分级拒答）、全链路追踪与 Prometheus 指标。
- **私有化与混合云协同**：支持通过 `L1_PUBLIC` / `L2_INTERNAL` / `L3_CONFIDENTIAL` 合规等级强制将敏感流量锁定在私有 GPU 节点，且自动 Fallback 绝不降级合规等级。
- **企业管理控制台**：内置现代化 React + TypeScript 管理后台，支持管理员账号密码登录（可撤销短期会话 `adm-maas-*`）、8 大业务视图与实时 Trace 链路抽屉。
- **高工程质量**：Python 3.10+ 全异步架构、`mypy --strict` 零错误、`ruff` 零告警、397 项自动化测试（~90% 分支覆盖率）、OpenSpec 规范驱动开发（SDD）。

---

## 系统架构

### 请求生命周期

```mermaid
flowchart LR
    C["Client / OpenAI SDK"] --> GW["API Gateway\n虚拟 Key 鉴权 · RPM/TPM 限流"]
    GW --> PRE["Pre-call Safety\nPII 脱敏 · 注入检测 · 敏感词审核"]
    PRE --> RTR["Smart Router\n硬过滤 · 合规边界 · SLA 加权打分"]
    RTR --> ADP["Prompt & Tool Adapter\n协议适配 · JSON/Reasoning 规范化"]
    ADP --> UP["Upstream Models\n私有 vLLM/SGLang · 公有云 API"]
    UP -->|"失败自动 Fallback"| RTR
    UP --> POST["Post-call Safety\nPII 可逆还原 · 输出审核"]
    POST --> C
    POST -.->|"异步旁路（零阻塞）"| BIL["Billing\nDecimal 计量 · 预算告警"]
    POST -.->|"异步旁路（零阻塞）"| OBS["Observability\nTrace · Prometheus · OTLP/Langfuse"]
```

### 七大核心模块

| 模块 | Capability ID | 核心需求范围 | 代码包 |
| :--- | :--- | :--- | :--- |
| **Model Registry** | `model-registry` | `REG-01` ~ `REG-06` 模型 CRUD、能力标签、YAML 声明式同步、周期性健康检查与降级恢复 | `src/maas_gateway/modules/registry` |
| **API Gateway** | `api-gateway` | `GW-01` ~ `GW-05` 租户/成本中心/虚拟 Key（`sk-maas-*`）、管理员短期会话（`adm-maas-*`）、RPM/TPM 滑动窗口限流、SSE 透传 | `src/maas_gateway/modules/gateway` |
| **Model Router** | `model-router` | `RTR-01` ~ `RTR-04` 硬过滤、合规边界校验、SLA 加权打分（成本/延迟/质量）、策略组、自动 Fallback | `src/maas_gateway/modules/router` |
| **Prompt & Tool Adapter** | `prompt-tool-adapter` | `ADP-01` ~ `ADP-05` 多厂商协议适配、场景 System Prompt 注入、Tool Calling 降级、结构化 JSON 校验、Reasoning 字段规范化 | `src/maas_gateway/modules/adapters` |
| **Billing & Metering** | `billing-metering` | `BIL-01` ~ `BIL-04` 异步 Token 计量、流式 `usage` 估算兜底、`Decimal(18,8)` 精确计费、预算硬限流与 Webhook 软阈值告警、CSV 导出 | `src/maas_gateway/modules/billing` |
| **Safety Guardrails** | `safety-guardrails` | `SAF-01` ~ `SAF-05` Pre/Post 双阶段流水线、中国常见 PII 检测与可逆脱敏、中英文提示注入打分、AC 敏感词 + 外部 Hook、分级拒答 | `src/maas_gateway/modules/safety` |
| **Observability** | `observability-tracing` | `OBS-01` ~ `OBS-05` W3C `traceparent` 透传、TTFT/TPOT/网关开销统计、Request Trace 持久化、Prometheus `/metrics`、OTLP & Langfuse 导出 | `src/maas_gateway/modules/observability` |

---

## 技术栈

| 层面 | 技术选型 |
| :--- | :--- |
| **后端运行时** | Python 3.10+ · `uv` 包管理 · FastAPI · uvicorn |
| **HTTP 与异步** | `httpx.AsyncClient`（全局连接池复用 + 显式超时） |
| **数据与迁移** | SQLAlchemy 2.0 Async · Alembic · SQLite (`aiosqlite`) / PostgreSQL (`asyncpg`) |
| **限流与缓存** | Redis Lua 原子滑动窗口（未配置 `MAAS_REDIS_URL` 时自动降级进程内实现） |
| **观测与日志** | `structlog`（JSON 结构化日志）· `prometheus-client` · OTLP/HTTP · Langfuse |
| **前端控制台** | React 19 · TypeScript · Vite · Tailwind CSS v4 · shadcn/ui · Lucide Icons |
| **测试与门禁** | `pytest` · `pytest-asyncio` · `respx` · `fakeredis` · `ruff` · `mypy --strict` |

---

## 目录结构

```text
.
├── README.md                        # 项目总览与使用手册（本文件）
├── PRD.md                           # 产品需求文档（需求编号基准）
├── AGENTS.md                        # 工程架构、分层依赖与编码规范约束
├── pyproject.toml                   # Python 依赖与 ruff / mypy / pytest 配置
├── alembic.ini                      # Alembic 迁移配置
├── .env.example                     # 环境变量模板（禁止提交真实 .env）
├── config/
│   ├── models.yaml                  # 默认模型注册配置
│   └── models.live.yaml             # 本地联调配置（私有 vLLM + DeepSeek 云模型）
├── migrations/                      # Alembic 数据库迁移脚本（0001 ~ 0007）
├── openspec/
│   ├── specs/                       # 7 大能力主规范（Single Source of Truth）
│   └── changes/                     # OpenSpec 增量变更与归档记录
├── scripts/
│   ├── start.ps1 / start.sh         # 一键迁移并启动后端网关
│   ├── verify_live_models.py        # 私有 vLLM + 云模型 + 智能路由 E2E 联调脚本
│   └── benchmark_overhead.py        # 网关附加开销 P99 基准测试脚本
├── docs/
│   └── vllm-node-startup.md         # 云 GPU 启动 vLLM 与本地 SSH 隧道联调指南
├── src/maas_gateway/
│   ├── main.py                      # create_app() 工厂与 lifespan 生命周期管理
│   ├── core/                        # 横切基础设施（config/db/redis/logging/errors/security/clock）
│   ├── api/
│   │   ├── v1/                      # 数据面：/v1/chat/completions, /v1/models
│   │   ├── admin/                   # 控制面：/admin/v1/{auth,models,policies,tenants,cost-centers,keys,billing,traces,stats}
│   │   ├── health.py / metrics.py   # /health, /health/ready, /metrics
│   │   └── deps.py                  # 虚拟 Key 鉴权与双轨管理员鉴权依赖
│   ├── pipeline/                    # 请求编排主干（ChatPipeline）
│   └── modules/                     # 7 大领域模块（严格按 service -> repository -> core 分层）
├── sites/
│   └── maas-gateway-console/        # React + TypeScript 企业管理控制台
└── tests/
    ├── unit/                        # 单元测试（纯逻辑，无 IO）
    └── integration/                 # 集成测试（临时 SQLite + respx mock 上游）
```

---

## 快速开始

### 前置依赖

- **Python 3.10+** 与 **[uv](https://docs.astral.sh/uv/)**
- **Node.js 20+** 与 **npm**（仅运行前端管理控制台时需要）

### 1. 安装依赖

```bash
# 安装后端依赖（含开发与测试工具）
uv sync

# 安装前端控制台依赖
cd sites/maas-gateway-console
npm install
cd ../..
```

### 2. 配置环境变量

```bash
cp .env.example .env
```

按需编辑 `.env`（**切勿将 `.env` 或真实密钥提交到 Git**）：

- 本地开发默认使用 SQLite（`./data/maas.db`）和内存滑动窗口限流，开箱即用。
- 管理员登录默认初始账号：`admin` / `admin123`（可通过 `MAAS_ADMIN_BOOTSTRAP_*` 自定义）。
- 如需接入上游模型，填入对应环境变量（例如 `VLLM_LOCAL_API_KEY`、`DEEPSEEK_API_KEY`），模型配置仅通过 `api_key_ref` 引用变量名。

### 3. 启动后端网关（默认端口 `8080`）

**Windows (PowerShell)：**

```powershell
$env:NO_PROXY="127.0.0.1,localhost"
.\scripts\start.ps1
```

**Linux / macOS：**

```bash
chmod +x scripts/start.sh
./scripts/start.sh
```

脚本会自动加载 `.env`、执行 `uv run alembic upgrade head` 同步数据库表结构、在首次启动时播种默认管理员账号，并启动 `uvicorn`（健康检查：`http://127.0.0.1:8080/health`）。

### 4. 启动企业管理控制台（默认端口 `5173`）

```bash
cd sites/maas-gateway-console
npm run dev -- --host 127.0.0.1 --port 5173
```

浏览器打开 `http://127.0.0.1:5173`，使用默认管理员账号 `admin` / `admin123` 登录即可管理模型、路由策略、租户与虚拟 Key、账单预算、安全护栏及请求追踪。

---

## 对接真实私有 vLLM 与云模型

如需将云端 RTX 4090 / A100 上的私有 vLLM 节点通过 SSH 端口映射接入本地网关，并与 DeepSeek 等公有云 API 协同路由，请参考完整操作指南：

- 详细文档：[docs/vllm-node-startup.md](docs/vllm-node-startup.md)
- 联调模型配置：[config/models.live.yaml](config/models.live.yaml)
- 自动化端到端联调脚本：

```bash
# 将 .env 中 MAAS_MODELS_CONFIG 设为 config/models.live.yaml 并重启后端后执行
uv run python scripts/verify_live_models.py
```

---

## API 速查

### 1. 数据面接口（OpenAI 兼容，使用虚拟 Key `sk-maas-*`）

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `POST` | `/v1/chat/completions` | 对话补全（支持 `stream: true` SSE 流式与 `tools` / `response_format`） |
| `GET` | `/v1/models` | 列出当前虚拟 Key 有权访问的活跃模型 |

**扩展请求头（可选）：**

- `X-Maas-Scene`：场景标识（如 `coding`、`chat`、`rag`），触发对应 System Prompt 模板
- `X-Maas-SLA`：路由目标（`balanced` / `low_cost` / `low_latency` / `high_quality`）
- `X-Maas-Compliance`：数据合规等级（`L1_PUBLIC` / `L2_INTERNAL` / `L3_CONFIDENTIAL`）
- `X-Maas-Policy-Group`：引用预配置路由策略组

**扩展响应头：**

- `X-Maas-Trace-Id`：32 位十六进制全链路追踪 ID
- `X-Maas-Model-Used`：实际命中的模型 ID
- `X-Maas-Route-Reason`：路由决策摘要
- `X-Maas-Fallback-Used`：是否触发了自动 Fallback（`true` / `false`）
- `X-Maas-Safety-Action`：安全护栏处置动作（如有）

**OpenAI Python SDK 调用示例：**

```python
from openai import OpenAI

client = OpenAI(
    base_url="http://127.0.0.1:8080/v1",
    api_key="sk-maas-your-virtual-key",
)

resp = client.chat.completions.create(
    model="auto",  # 交由智能路由器按 SLA 与合规等级自动选型
    messages=[{"role": "user", "content": "用 Python 写一个快速排序"}],
    extra_headers={
        "X-Maas-SLA": "balanced",
        "X-Maas-Compliance": "L3_CONFIDENTIAL",
    },
)
print(resp.choices[0].message.content)
```

### 2. 控制面接口（`/admin/v1/*`）

支持 **双轨鉴权**：
1. **浏览器控制台短期会话**：先调用 `POST /admin/v1/auth/login` 获取可撤销的 `adm-maas-*` 令牌；
2. **自动化脚本 / CI**：直接使用 `Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN>`。

> 安全隔离：控制面令牌（`adm-maas-*` / Master Token）不可用于 `/v1/*` 数据面接口；数据面虚拟 Key（`sk-maas-*`）不可用于 `/admin/v1/*` 控制面接口。

| 分组 | 端点 | 说明 |
| :--- | :--- | :--- |
| **管理员认证** | `POST /admin/v1/auth/login` · `POST /admin/v1/auth/logout` · `GET /admin/v1/auth/me` · `POST /admin/v1/auth/change-password` | 账号密码登录（scrypt）、短期会话签发与撤销、密码轮换 |
| **模型中心** | `GET/POST /admin/v1/models` · `GET/PATCH/DELETE /admin/v1/models/{id}` · `POST /admin/v1/models/{id}/healthcheck` | 模型注册、状态更新、手动健康探测 |
| **路由策略** | `GET/PUT /admin/v1/policies/routing` | SLA 权重与策略组热更新 |
| **多租户与 Key** | `GET/POST /admin/v1/tenants` · `GET/POST /admin/v1/cost-centers` · `GET/POST /admin/v1/keys` · `POST /admin/v1/keys/{id}/revoke` | 租户、成本中心预算与虚拟 Key 签发/吊销 |
| **用量与账单** | `GET /admin/v1/billing/summary` · `GET /admin/v1/billing/ledger` · `GET /admin/v1/billing/export?format=csv` | 多维度汇总、计量流水与 CSV 账单导出 |
| **安全护栏** | `GET/PUT /admin/v1/tenants/{id}/safety-policy` | 租户级 PII / 提示注入 / 敏感词 / 拒答策略热更新 |
| **观测追踪** | `GET /admin/v1/stats/overview` · `GET /admin/v1/traces` · `GET /admin/v1/traces/{trace_id}` | 控制面总览指标与单请求全链路 Trace 查询 |

### 3. 运维与监控端点

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/health` | 存活探针（Liveness） |
| `GET` | `/health/ready` | 就绪探针（校验数据库连接） |
| `GET` | `/metrics` | Prometheus 指标抓取端点（`maas_*` 指标族） |

---

## 核心环境变量参考

完整配置项请查看 [.env.example](.env.example)，所有环境变量均使用 `MAAS_` 前缀：

| 变量名 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `MAAS_DATABASE_URL` | `sqlite+aiosqlite:///./data/maas.db` | 异步数据库连接串（生产推荐 `postgresql+asyncpg://...`） |
| `MAAS_REDIS_URL` | `""` | Redis 连接串；留空则自动降级进程内滑动窗口限流 |
| `MAAS_ADMIN_MASTER_TOKEN` | `change-me` | 控制面静态 Master Token（生产务必替换为高熵随机值） |
| `MAAS_ADMIN_BOOTSTRAP_USERNAME` | `admin` | 初始超级管理员用户名（仅 `admin_users` 表为空时播种） |
| `MAAS_ADMIN_BOOTSTRAP_PASSWORD` | `admin123` | 初始超级管理员密码（生产务必修改） |
| `MAAS_ADMIN_SESSION_TTL_SECONDS` | `28800` | 管理员登录会话有效期（秒，默认 8 小时） |
| `MAAS_KEY_HASH_SALT` | `change-me` | 虚拟 Key 与会话令牌哈希加盐（生产务必替换） |
| `MAAS_MODELS_CONFIG` | `config/models.yaml` | 启动时自动同步的模型注册表 YAML 路径 |
| `MAAS_HEALTHCHECK_ENABLED` | `true` | 是否开启后台定时模型健康探测 |
| `MAAS_BILLING_ALERT_WEBHOOK_URL` | `""` | 预算软阈值告警 Webhook 地址（留空不推送） |
| `MAAS_OBS_OTLP_ENDPOINT` | `""` | OpenTelemetry OTLP/HTTP Trace 导出地址 |
| `MAAS_OBS_LANGFUSE_HOST` | `""` | Langfuse 异步 Trace 导出地址 |

---

## 开发、测试与质量门禁

### 后端质量检查（提交前必过）

```bash
uv run ruff check .
uv run ruff format --check .
uv run mypy src
uv run pytest
```

### 网关附加开销基准测试

```bash
uv run python scripts/benchmark_overhead.py
```

### 前端检查与生产构建

```bash
cd sites/maas-gateway-console
npm run lint
npm run build
```

---

## 相关文档

- 产品需求规格书：[PRD.md](PRD.md)
- 工程架构与编码约束：[AGENTS.md](AGENTS.md)
- 能力规范库：[openspec/specs/](openspec/specs/)
- 云 GPU vLLM 部署与本地联调指南：[docs/vllm-node-startup.md](docs/vllm-node-startup.md)
