## 1. 网关附加开销压测脚本（NFR 网关附加延迟）
- [ ] 1.1 新建 `scripts/benchmark_overhead.py`，实现异步并发压测引擎（支持内置零延迟 Mock 模式与 `--base-url` 外部模式、非流式与 SSE 流式、预热、百分位统计、JSON/表格输出与 `--max-p99-ms` 门禁退出码）。
- [ ] 1.2 在全链路开启状态下本地运行 `uv run python scripts/benchmark_overhead.py`，验证 `gateway_overhead_ms` P99 < 30 ms；若发现热点瓶颈则针对性优化。

## 2. 测试与验证
- [ ] 2.1 新增 `tests/unit/test_benchmark_overhead.py`（验证百分位计算、阈值超标返回失败、以及轻量冒烟压测全链路 `errors == 0`）。
- [ ] 2.2 运行 `ruff check`、`ruff format --check`、`mypy src` 与全量 `pytest`，确保全部通过且覆盖率达标。
