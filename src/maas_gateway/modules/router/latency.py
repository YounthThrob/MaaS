"""In-memory EWMA live TTFT latency tracker for latency-aware model routing (RTR-03)."""


class LatencyTracker:
    """Tracks per-model exponentially weighted moving average (EWMA) TTFT in milliseconds."""

    def __init__(self, *, alpha: float = 0.3) -> None:
        if not 0.0 < alpha <= 1.0:
            raise ValueError("alpha must be in (0.0, 1.0]")
        self._alpha = alpha
        self._ewma_ms: dict[str, float] = {}

    def record(self, model_id: str, ttft_ms: float) -> float:
        """Record a measured TTFT sample (ms) and return the updated EWMA value."""
        sample = max(0.0, float(ttft_ms))
        prev = self._ewma_ms.get(model_id)
        updated = sample if prev is None else (self._alpha * sample + (1.0 - self._alpha) * prev)
        self._ewma_ms[model_id] = updated
        return updated

    def get_ttft(self, model_id: str) -> float | None:
        """Return the current EWMA TTFT in ms for model_id, or None if no samples exist."""
        return self._ewma_ms.get(model_id)

    def reset(self, model_id: str | None = None) -> None:
        """Clear tracked TTFT samples for one model or all models."""
        if model_id is None:
            self._ewma_ms.clear()
        else:
            self._ewma_ms.pop(model_id, None)
