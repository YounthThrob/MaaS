# Change: 运维人员可以运行压测脚本验证网关附加开销，从而确认 P99 < 30 ms

## Why
PRD §6.2 与 `AGENTS.md §5.2` 明确要求网关自身附加开销 `gateway_overhead_ms` P99 < 30 ms（不含上游推理与外部审核网络耗时）。随着认证、限流、PII/注入/内容安全护栏、智能路由、Adapter、计费和可观测全链路接入，需要一套可复现的自动化压测与性能验收脚本，持续验证网关热路径性能达标。

## What Changes
- 新增可复用基准测试模块与 CLI 脚本 `scripts/benchmark_overhead.py`：
  - 基于 `httpx.AsyncClient(transport=ASGITransport(app=app))` 与零延迟 `respx` / 本地 mock 上游，隔离网络波动，精确度量网关自身热路径延迟；
  - 在开启完整热路径（虚拟 Key 缓存鉴权 + 滑动窗口限流 + PII/注入/内容安全 Pre/Post-call + 智能路由打分 + Adapter + 异步 Billing/Observability 旁路）的条件下，支持自定义并发数（`--concurrency`）与总请求数（`--requests`），分别压测非流式与 SSE 流式场景；
  - 采集并统计 `gateway_overhead_ms`（从 Trace 与端到端零延迟上游计时汇总）的 `min`、`P50`、`P95`、`P99`、`max` 与 RPS；
  - 输出结构化 JSON 或表格报告，并支持 `--max-p99-ms`（默认 `30.0`）断言门禁（超标返回非零退出码）。
- 新增单元测试与轻量冒烟压测用例，验证百分位统计与网关附加开销门禁。

## Impact
- Affected specs: `observability-tracing`
- Affected code:
  - `scripts/benchmark_overhead.py`（新增）
  - `tests/unit/test_benchmark_overhead.py`（新增）
