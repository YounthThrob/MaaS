## Context
PRD §6.2 规定 `gateway_overhead_ms` P99 < 30 ms（不含上游推理网络耗时）。我们需要一个零外部服务依赖、可本地和 CI 一键执行的异步基准压测脚本，真实走过完整 FastAPI + Pipeline 全链路。

## Goals / Non-Goals
- **Goals**：
  - `scripts/benchmark_overhead.py` 纯异步实现（`asyncio` + `httpx.AsyncClient`），不引入 `locust` / `wrk` 等额外依赖。
  - 支持两种模式：
    1. **内置零延迟 Mock 模式（默认）**：自动初始化临时 SQLite、注册模型与租户/Key（启用 PII + 注入 + 内容审核），通过 `respx` Mock 零延迟上游，先预热（warmup）再并发压测，精确测出网关纯附加开销。
    2. **外部目标模式（`--base-url` + `--api-key`）**：支持直接压测已启动的真实网关实例。
  - 输出包含 `non_streaming` 与 `streaming` 两组指标：`count`、`errors`、`rps`、`p50_ms`、`p95_ms`、`p99_ms`、`max_ms`、`passed`（`p99_ms <= max_p99_ms`）。
  - 压测结束后自动检查是否触发任何热路径性能回退，若 P99 超过阈值（默认 `30.0 ms`）退出码为 `1`。
- **Non-Goals**：
  - 不用于测量 GPU 推理吞吐（tokens/s）；仅聚焦于网关自身附加延迟 `gateway_overhead_ms`。

## Decisions
1. **零延迟度量准确性**：
   - 使用 `time.perf_counter()` 记录每次请求耗时并结合 `request_traces.gateway_overhead_ms` 验证，预热请求不计入统计（避免冷启动与缓存填充干扰）。
2. **测试稳定性**：
   - 在 `tests/unit/test_benchmark_overhead.py` 中运行轻量级冒烟压测（如 `requests=20, concurrency=4`）验证脚本可正常运行并输出合法统计，同时在独立单测中验证百分位计算与阈值断言逻辑，避免 CI 机器抖动导致偶发失败。
