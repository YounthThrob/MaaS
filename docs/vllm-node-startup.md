# vLLM 私有推理节点启动与 MaaS Gateway 接入指南

> 本文基于 RTX 4090（24 GB 显存）云端 GPU 实例实战经验整理，提供 **vLLM 推理节点部署、本地化模型加载、`tmux` 后台托管** 以及 **接入本仓库 MaaS Gateway（替换过渡网关）** 的完整操作手册。

---

## 1. 架构与端口规划

```mermaid
flowchart LR
    Console["管理平台前端 (localhost:5173)"] -->|"Proxy /admin/v1/*"| GW["MaaS Gateway (0.0.0.0:8080)"]
    Client["业务客户端 / OpenAI SDK"] -->|"Bearer sk-maas-*"| GW
    GW -->|"Bearer $VLLM_LOCAL_API_KEY"| VLLM["vLLM 推理引擎 (127.0.0.1:8000)"]
    GW -->|"Bearer $DEEPSEEK_API_KEY (可选)"| DS["DeepSeek Cloud API"]
    VLLM -->|"AWQ Marlin Kernel"| GPU["RTX 4090 24GB (Qwen2.5-14B-Instruct-AWQ)"]
    Disk[("50 GB 数据盘 (/root/rivermind-data)")] -.->|"独立 venv / 模型权重 / 缓存"| VLLM
```

- **安全约定**：vLLM 仅绑定 `127.0.0.1:8000`（不直接对外暴露），所有外部业务流量统一经 MaaS Gateway（`:8080`）完成虚拟 Key 鉴权、限流、安全护栏、智能路由与计量后再转发。

---

## 2. 环境核验与数据盘目录规划

登录 GPU 实例后，先确认 GPU 驱动、CUDA 版本与数据盘挂载点：

```bash
nvidia-smi
df -h
```

参考实测基线：
- **GPU**：NVIDIA RTX 4090（24 GB 显存），镜像 `PyTorch 2.12.1 / CUDA 13.0 / Python 3.12 / Ubuntu 22.04`
- **系统盘 `/`**：通常仅 30 GB，**严禁将模型权重、虚拟环境或缓存放在系统盘**
- **数据盘 `/root/rivermind-data`**：50 GB，统一存放 `venvs`、`models` 及各类缓存

初始化目录并将镜像与缓存环境变量写入 `~/.bashrc`：

```bash
export DATA_DIR=/root/rivermind-data
mkdir -p "$DATA_DIR"/{hf_cache,uv_cache,modelscope_cache,models,venvs,maas}

cat << 'EOF' >> ~/.bashrc
export DATA_DIR=/root/rivermind-data
export HF_HOME=/root/rivermind-data/hf_cache
export UV_CACHE_DIR=/root/rivermind-data/uv_cache
export MODELSCOPE_CACHE=/root/rivermind-data/modelscope_cache
export UV_DEFAULT_INDEX="https://pypi.tuna.tsinghua.edu.cn/simple"
export UV_HTTP_TIMEOUT=300
EOF

source ~/.bashrc
```

---

## 3. 安装 vLLM 并本地化下载模型

### 3.1 创建独立虚拟环境并安装 `vllm` 与 `modelscope`

```bash
pip install -U uv -i https://pypi.tuna.tsinghua.edu.cn/simple
uv venv /root/rivermind-data/venvs/vllm --python 3.12
source /root/rivermind-data/venvs/vllm/bin/activate

# 注意：国内节点请勿加 --torch-backend auto，直接使用清华源
uv pip install vllm modelscope
```

### 3.2 通过 ModelScope 下载 `Qwen2.5-14B-Instruct-AWQ` 至数据盘

先下载到本地目录再启动 vLLM，可彻底避免启动时访问海外 Hugging Face 超时，同时实现秒级重启：

```bash
modelscope download \
  --model Qwen/Qwen2.5-14B-Instruct-AWQ \
  --local_dir /root/rivermind-data/models/Qwen2.5-14B-Instruct-AWQ
```

> 4-bit AWQ 权重仅占约 9–10 GB 显存，在 24 GB RTX 4090 上可留出充足 KV Cache 支持 `8192` 上下文与多用户并发。

---

## 4. 启动 vLLM 推理节点（`tmux` 后台托管）

### 4.1 创建 `tmux` 会话

```bash
tmux new -s vllm
```

### 4.2 设置内部鉴权密钥并启动 `vllm serve`

在 `tmux` 会话中执行（密钥通过环境变量注入，勿提交至 Git）：

```bash
source ~/.bashrc
source /root/rivermind-data/venvs/vllm/bin/activate

# 自行替换为高强度随机密钥，并与 MaaS Gateway .env 中的 VLLM_LOCAL_API_KEY 保持一致
export VLLM_LOCAL_API_KEY="replace-with-strong-internal-secret"

vllm serve /root/rivermind-data/models/Qwen2.5-14B-Instruct-AWQ \
  --host 127.0.0.1 \
  --port 8000 \
  --served-model-name qwen-14b \
  --api-key "${VLLM_LOCAL_API_KEY}" \
  --max-model-len 8192 \
  --gpu-memory-utilization 0.88 \
  --enable-prefix-caching \
  --enable-auto-tool-choice \
  --tool-call-parser hermes
```

关键参数说明：
- `--served-model-name qwen-14b`：与本仓库 [`config/models.yaml`](../config/models.yaml) / [`config/models.live.yaml`](../config/models.live.yaml) 中的 `upstream_model: qwen-14b` 严格对齐。
- `--gpu-memory-utilization 0.88`：为系统与并发 KV Cache 预留显存余量。
- `--enable-prefix-caching`：开启 Prefix Caching，显著降低多轮对话与相同 System Prompt 的 TTFT。
- `--enable-auto-tool-choice --tool-call-parser hermes`：启用 Qwen2.5 原生 OpenAI Tool Calling 解析（对应 PRD `ADP-03`）。

等待终端输出 `INFO: Application startup complete.` 后，按 **`Ctrl+B`** 再按 **`D`** 脱离 `tmux` 会话，进程将在后台持续运行。

---

## 5. 验证 vLLM 节点

```bash
# 1. 检查模型列表
curl http://127.0.0.1:8000/v1/models \
  -H "Authorization: Bearer ${VLLM_LOCAL_API_KEY}"

# 2. 发起单轮推理测试
curl http://127.0.0.1:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${VLLM_LOCAL_API_KEY}" \
  -d '{
    "model": "qwen-14b",
    "messages": [{"role": "user", "content": "Hello! Confirm you are running in one sentence."}]
  }'
```

---

## 6. 接入本仓库 MaaS Gateway

### 6.1 配置 `.env`

在项目根目录复制模板并填写密钥（`.env` 已在 `.gitignore` 中排除）：

```bash
cp .env.example .env
```

编辑 `.env` 中的关键变量：

```dotenv
MAAS_ADMIN_MASTER_TOKEN=<你的管理员Token>
MAAS_KEY_HASH_SALT=<随机加盐字符串>
MAAS_MODELS_CONFIG=config/models.yaml

# 与 vLLM 启动命令中的 --api-key 一致
VLLM_LOCAL_API_KEY=<与上方一致的内部密钥>

# 如同时启用 DeepSeek 云模型，填入后在 config/models.yaml 取消 deepseek-chat 注释
# DEEPSEEK_API_KEY=<你的DeepSeek API Key>
```

### 6.2 核对 `config/models.yaml`

确认 [`config/models.yaml`](../config/models.yaml) 中 `qwen-14b-private` 的配置与 vLLM 启动参数匹配：
- `api_base: http://127.0.0.1:8000/v1`（若跨机部署或通过 SSH 隧道转发，改为对应地址）
- `upstream_model: qwen-14b`（必须与 `--served-model-name` 完全一致）
- `api_key_ref: VLLM_LOCAL_API_KEY`

### 6.3 启动 MaaS Gateway（云端共置运行）

在云端实例另起独立 `tmux` 会话直接运行（与 vLLM 同机，无需 SSH 隧道）：

```bash
tmux new -s maas-gateway
./scripts/start.sh
```

启动后可验证健康检查与模型探测：

```bash
curl http://127.0.0.1:8080/health/ready
curl -X POST http://127.0.0.1:8080/admin/v1/models/qwen-14b-private/healthcheck \
  -H "Authorization: Bearer ${MAAS_ADMIN_MASTER_TOKEN}"
```

---

## 7. 本地开发联调策略（Windows / macOS 连接云端 vLLM + DeepSeek + 管理控制台）

日常在本地开发或演示时，按是否需要调用私有 GPU 节点分为两种联调模式：

| 联调模式 | 是否需开启云端 GPU / vLLM | 适用场景 |
| :--- | :---: | :--- |
| **轻量模式（仅 DeepSeek + 控制台）** | 否（节省按量 GPU 费用） | 调试控制面 API、管理前端、账单/Trace/安全护栏；`qwen-14b-private` 会自动熔断为 `degraded`，不影响 DeepSeek |
| **全链路模式（vLLM + DeepSeek + 智能路由）** | 是（需建 SSH 端口映射） | 验证私有节点推理、流式、Tool Calling、`L3_CONFIDENTIAL` 合规路由与故障 Fallback |

### 7.1 `VLLM_LOCAL_API_KEY` 生成与对齐说明

`VLLM_LOCAL_API_KEY` 并非云厂商颁发的密钥，而是**云端 vLLM 与本机 MaaS Gateway 之间的共享内部密码**，只要两端一致即可：

```bash
# 生成一串随机内部密钥（示例）
openssl rand -hex 20
```

- 云端 `vllm serve` 启动参数传入：`--api-key "<同一串密钥>"`
- 本机 `.env`（已被 `.gitignore` 忽略，禁止提交 Git）中写入：`VLLM_LOCAL_API_KEY=<同一串密钥>`
- 若同时联调 DeepSeek，在 `.env` 中设置 `MAAS_MODELS_CONFIG=config/models.live.yaml` 与 `DEEPSEEK_API_KEY=<你的 DeepSeek API Key>`

### 7.2 实际本地联调标准操作流程（端到端顺序）

按以下 6 步依次执行，即可完成从云端模型拉起到本地网关、管理后台与全链路验收：

1. **第一步：云端启动 vLLM 推理服务**
   登录云端 RTX 4090 实例，在 `tmux` 会话中启动 `vllm serve`（确保 `--served-model-name qwen-14b` 且 `--api-key` 与本机 `.env` 的 `VLLM_LOCAL_API_KEY` 一致）：
   ```bash
   tmux attach -t vllm || tmux new -s vllm
   source ~/.bashrc
   source /root/rivermind-data/venvs/vllm/bin/activate

   vllm serve /root/rivermind-data/models/Qwen2.5-14B-Instruct-AWQ \
     --host 127.0.0.1 \
     --port 8000 \
     --served-model-name qwen-14b \
     --api-key "<你的VLLM_LOCAL_API_KEY>" \
     --max-model-len 8192 \
     --gpu-memory-utilization 0.88 \
     --enable-prefix-caching \
     --enable-auto-tool-choice \
     --tool-call-parser hermes
   ```
   看到 `INFO: Application startup complete.` 后，按 **`Ctrl+B`** 再按 **`D`** 挂起后台（下图示例同时展示了收到本机转发请求时的日志输出，若出现 `401 Unauthorized` 则是两侧 `--api-key` 与 `VLLM_LOCAL_API_KEY` 不一致）：

   ![vLLM 启动完成与请求日志](./images/vllm-startup-complete.png)

2. **第二步：本机 PowerShell 建立 SSH 端口映射（保持窗口常开）**
   在云平台控制台查看实例的 SSH 连接信息（地址、端口、用户名、密码，下图中密码已脱敏）：

   ![云主机 SSH 连接信息示例](./images/ssh-connection-info.png)

   在本机 PowerShell 执行端口转发命令，将云端 `127.0.0.1:8000` 映射至本机 `127.0.0.1:8000`（加 `-o ServerAliveInterval=30` 防闲置断开）：
   ```powershell
   ssh -CN -o ServerAliveInterval=30 -L 8000:127.0.0.1:8000 -p 30067 root@sh01-ssh.gpuhome.cc
   ```
   输入密码后光标静默停留即表示连接已建立，**不要关闭该终端**。可在另一个 PowerShell 窗口中自测返回 `qwen-14b`：
   ```powershell
   curl.exe --noproxy "*" http://127.0.0.1:8000/v1/models -H "Authorization: Bearer <你的VLLM_LOCAL_API_KEY>"
   ```

3. **第三步：核对本机 `.env` 配置**
   在项目根目录确认 `.env`（已被 `.gitignore` 忽略，禁止提交 Git）包含：
   ```dotenv
   MAAS_MODELS_CONFIG=config/models.live.yaml
   MAAS_ADMIN_MASTER_TOKEN=<你的管理员Token>
   VLLM_LOCAL_API_KEY=<与云端 --api-key 完全一致>
   DEEPSEEK_API_KEY=<你的 DeepSeek API Key>
   ```

4. **第四步：启动 MaaS Gateway 后端**
   设置 `NO_PROXY` 避免本机系统代理拦截 `127.0.0.1`，再运行一键脚本（自动加载 `.env`、执行 Alembic 迁移并启动 `:8080`）：
   ```powershell
   $env:NO_PROXY="127.0.0.1,localhost"
   .\scripts\start.ps1
   ```

5. **第五步：执行一键全链路验收**
   依次验证 vLLM 健康探测 + 非流式/SSE 流式、DeepSeek API、`L3_CONFIDENTIAL` → `qwen-14b-private` / `high_quality` → `deepseek-chat` 智能路由以及计费与观测落盘：
   ```powershell
   $env:NO_PROXY="127.0.0.1,localhost"
   uv run python scripts/verify_live_models.py

   # 如未开启云端 GPU，仅验收 DeepSeek API：
   uv run python scripts/verify_live_models.py --skip-vllm
   ```

6. **第六步：启动管理平台前端控制台**
   ```powershell
   cd sites\maas-gateway-console
   npm run dev
   ```
   浏览器打开 `http://localhost:5173`（Vite 已内置 `/admin`、`/v1`、`/health`、`/metrics` 代理至 `127.0.0.1:8080`），在「系统设置」页填写 `MAAS_ADMIN_MASTER_TOKEN` 并点击「测试连通性与鉴权」，即可在控制台实时查看模型状态、调整路由权重、签发虚拟 Key、配置安全策略及查询账单与 Trace。

---

## 8. 常见踩坑与日常运维速查

### 常见问题

| 问题现象 | 原因 | 解决方法 |
| :--- | :--- | :--- |
| `uv pip install vllm --torch-backend auto` 超时 | 国内直连 `pypi.org` / `download.pytorch.org` 超时 | 去掉 `--torch-backend auto`，使用清华源并设置 `UV_HTTP_TIMEOUT=300` |
| `vllm serve Qwen/...` 卡在 `non-default args` 或 `safetensors` 校验超时 | vLLM 内部元数据校验仍访问海外 Hugging Face | 先用 `modelscope download --local_dir` 下载完整目录，再从本地路径启动 |
| 系统盘爆满导致进程崩溃 | 默认 `~/.cache` 写入 30 GB 系统盘 | 将 `HF_HOME`、`UV_CACHE_DIR`、`MODELSCOPE_CACHE` 与 `venvs` 全部指向 `/root/rivermind-data` |
| 网关调用 vLLM 返回 `404 model not found` | `config/models.yaml` 的 `upstream_model` 与 `--served-model-name` 不一致 | 确保两者完全一致（如均为 `qwen-14b`） |
| 网关调用 vLLM 返回 `401 Unauthorized` | 云端 `vllm serve --api-key` 与本机 `.env` 中的 `VLLM_LOCAL_API_KEY` 不一致 | 在云端执行 `ps aux \| grep "vllm serve"` 核对 `--api-key` 并同步更新本机 `.env` |
| 本地访问 `127.0.0.1:8000` 返回 `502` 或 `ConnectError` | 本机开启了系统代理拦截回环地址，或 SSH 隧道已断开 | 启动网关/脚本前设置 `$env:NO_PROXY="127.0.0.1,localhost"`，并确认 SSH 隧道窗口处于活跃状态 |

### 常用运维命令

```bash
# 查看所有后台会话
tmux ls

# 查看 vLLM 或网关实时日志（退出请按 Ctrl+B 后按 D，切勿按 Ctrl+C）
tmux attach -t vllm
tmux attach -t maas-gateway

# 实时监控 GPU 显存与利用率
watch -n 2 nvidia-smi

# 查看系统盘与数据盘剩余空间
df -h
```
