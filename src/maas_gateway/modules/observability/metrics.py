"""Prometheus metrics registry and 6 standard maas_* metrics (OBS-04, PRD §5.1)."""

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    generate_latest,
)


class MaasMetrics:
    """Isolated CollectorRegistry holding all 6 low-cardinality MaaS Gateway Prometheus metrics."""

    def __init__(self) -> None:
        self._registry = CollectorRegistry()
        self.requests_total = Counter(
            "maas_requests_total",
            "Total number of chat completion requests processed by MaaS Gateway",
            ["tenant", "model", "status", "fallback"],
            registry=self._registry,
        )
        self.ttft_seconds = Histogram(
            "maas_ttft_seconds",
            "Time To First Token (TTFT) in seconds per model",
            ["model"],
            buckets=(0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0),
            registry=self._registry,
        )
        self.tpot_seconds = Histogram(
            "maas_tpot_seconds",
            "Time Per Output Token (TPOT) in seconds per model",
            ["model"],
            buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0),
            registry=self._registry,
        )
        self.tokens_total = Counter(
            "maas_tokens_total",
            "Total number of prompt and completion tokens processed",
            ["tenant", "model", "type"],
            registry=self._registry,
        )
        self.safety_blocks_total = Counter(
            "maas_safety_blocks_total",
            "Total number of requests or responses blocked by safety guardrails",
            ["tenant", "rule_type"],
            registry=self._registry,
        )
        self.upstream_errors_total = Counter(
            "maas_upstream_errors_total",
            "Total number of upstream inference errors per model and error type",
            ["model", "error_type"],
            registry=self._registry,
        )

    def record_request(
        self,
        *,
        tenant: str,
        model: str,
        status_code: int,
        fallback_used: bool,
        ttft_ms: float | None = None,
        tpot_ms: float | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> None:
        """Increment request/token counters and observe TTFT/TPOT histograms."""
        self.requests_total.labels(
            tenant=tenant,
            model=model,
            status=str(status_code),
            fallback="true" if fallback_used else "false",
        ).inc()

        if ttft_ms is not None and ttft_ms >= 0.0:
            self.ttft_seconds.labels(model=model).observe(ttft_ms / 1000.0)
        if tpot_ms is not None and tpot_ms >= 0.0:
            self.tpot_seconds.labels(model=model).observe(tpot_ms / 1000.0)
        if prompt_tokens > 0:
            self.tokens_total.labels(tenant=tenant, model=model, type="prompt").inc(prompt_tokens)
        if completion_tokens > 0:
            self.tokens_total.labels(tenant=tenant, model=model, type="completion").inc(
                completion_tokens
            )

    def record_upstream_error(self, *, model: str, error_type: str) -> None:
        """Increment upstream error counter for a model and error category."""
        self.upstream_errors_total.labels(model=model, error_type=error_type).inc()

    def record_safety_block(self, *, tenant: str, rule_type: str) -> None:
        """Increment safety block counter for a tenant and safety rule type."""
        self.safety_blocks_total.labels(tenant=tenant, rule_type=rule_type).inc()

    def render_prometheus(self) -> tuple[bytes, str]:
        """Serialize all registered metrics into standard Prometheus text exposition format."""
        return generate_latest(self._registry), CONTENT_TYPE_LATEST
