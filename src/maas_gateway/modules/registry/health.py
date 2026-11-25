"""Periodic upstream model health probing, circuit breaking, and recovery (REG-05)."""

import asyncio
import contextlib
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

from maas_gateway.core.clock import Clock
from maas_gateway.core.logging import get_logger
from maas_gateway.core.security import SecretRefError, resolve_secret_ref
from maas_gateway.modules.registry.schemas import (
    HealthStatus,
    ModelHealthCheckResult,
    ModelRecord,
)
from maas_gateway.modules.registry.service import RegistryService

_logger = get_logger("maas_gateway.registry.health")


@dataclass(frozen=True)
class ProbeOutcome:
    """Normalized result of a single upstream health probe."""

    healthy: bool
    latency_ms: int
    error: str | None = None


class UpstreamProber(Protocol):
    """Pluggable protocol for probing an upstream model endpoint."""

    async def probe(self, model: ModelRecord) -> ProbeOutcome:
        """Execute a single health probe against the model's upstream endpoint."""
        ...


class HttpUpstreamProber:
    """Default httpx-based prober supporting {api_base}/models with /health fallback."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        *,
        timeout_seconds: float = 5.0,
    ) -> None:
        self._http_client = http_client
        self._timeout_seconds = timeout_seconds

    async def probe(self, model: ModelRecord) -> ProbeOutcome:
        """Probe upstream /models (falling back to /health on 404 when api_base ends with /v1)."""
        start = time.perf_counter()
        headers: dict[str, str] = {}
        if model.api_key_ref:
            try:
                api_key = resolve_secret_ref(model.api_key_ref)
            except SecretRefError:
                elapsed_ms = max(0, int((time.perf_counter() - start) * 1000))
                return ProbeOutcome(
                    healthy=False,
                    latency_ms=elapsed_ms,
                    error=f"missing_secret_ref:{model.api_key_ref}",
                )
            headers["Authorization"] = f"Bearer {api_key}"

        base = model.api_base.rstrip("/")
        primary_url = f"{base}/models"
        timeout = httpx.Timeout(self._timeout_seconds)

        try:
            resp = await self._http_client.get(primary_url, headers=headers, timeout=timeout)
            if resp.status_code == 404 and base.endswith("/v1"):
                fallback_url = f"{base[:-3]}/health"
                resp = await self._http_client.get(fallback_url, headers=headers, timeout=timeout)
        except httpx.TimeoutException:
            elapsed_ms = max(0, int((time.perf_counter() - start) * 1000))
            return ProbeOutcome(healthy=False, latency_ms=elapsed_ms, error="timeout")
        except httpx.RequestError:
            elapsed_ms = max(0, int((time.perf_counter() - start) * 1000))
            return ProbeOutcome(healthy=False, latency_ms=elapsed_ms, error="connection_error")

        elapsed_ms = max(0, int((time.perf_counter() - start) * 1000))
        if 200 <= resp.status_code < 300:
            return ProbeOutcome(healthy=True, latency_ms=elapsed_ms, error=None)
        return ProbeOutcome(
            healthy=False,
            latency_ms=elapsed_ms,
            error=f"http_{resp.status_code}",
        )


@dataclass
class _TrackerState:
    baseline_status: HealthStatus
    consecutive_failures: int = 0
    consecutive_successes: int = 0


class ModelHealthTracker:
    """In-memory consecutive failure/success state machine for circuit breaking & recovery."""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        recovery_threshold: int = 1,
    ) -> None:
        self._failure_threshold = max(1, failure_threshold)
        self._recovery_threshold = max(1, recovery_threshold)
        self._states: dict[str, _TrackerState] = {}

    def record_outcome(
        self,
        model_id: str,
        current_status: HealthStatus,
        *,
        healthy: bool,
    ) -> HealthStatus:
        """Advance state machine for model_id and return target HealthStatus."""
        if current_status is HealthStatus.DISABLED:
            self._states.pop(model_id, None)
            return HealthStatus.DISABLED

        state = self._states.get(model_id)
        if state is None or state.baseline_status is not current_status:
            state = _TrackerState(baseline_status=current_status)
            self._states[model_id] = state

        if current_status is HealthStatus.ACTIVE:
            if healthy:
                state.consecutive_failures = 0
                state.consecutive_successes = 0
                return HealthStatus.ACTIVE
            state.consecutive_failures += 1
            state.consecutive_successes = 0
            if state.consecutive_failures >= self._failure_threshold:
                state.baseline_status = HealthStatus.DEGRADED
                state.consecutive_failures = 0
                return HealthStatus.DEGRADED
            return HealthStatus.ACTIVE

        # current_status is HealthStatus.DEGRADED
        if not healthy:
            state.consecutive_successes = 0
            state.consecutive_failures = 0
            return HealthStatus.DEGRADED
        state.consecutive_successes += 1
        state.consecutive_failures = 0
        if state.consecutive_successes >= self._recovery_threshold:
            state.baseline_status = HealthStatus.ACTIVE
            state.consecutive_successes = 0
            return HealthStatus.ACTIVE
        return HealthStatus.DEGRADED

    def reset(self, model_id: str) -> None:
        """Clear tracked counters for a model."""
        self._states.pop(model_id, None)


class ModelHealthChecker:
    """Coordinates periodic background probing and on-demand manual model health checks."""

    def __init__(
        self,
        registry: RegistryService,
        prober: UpstreamProber,
        clock: Clock,
        *,
        interval_seconds: float = 30.0,
        failure_threshold: int = 3,
        recovery_threshold: int = 1,
        concurrency: int = 10,
    ) -> None:
        self._registry = registry
        self._prober = prober
        self._clock = clock
        self._interval_seconds = interval_seconds
        self._concurrency = max(1, concurrency)
        self._tracker = ModelHealthTracker(
            failure_threshold=failure_threshold,
            recovery_threshold=recovery_threshold,
        )
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None

    async def _evaluate_model(self, model: ModelRecord) -> ModelHealthCheckResult:
        previous_status = model.health_status
        outcome = await self._prober.probe(model)
        checked_at = self._clock.now()

        if previous_status is HealthStatus.DISABLED:
            self._tracker.reset(model.model_id)
            _logger.info(
                "model_healthcheck_completed",
                model_id=model.model_id,
                healthy=outcome.healthy,
                health_status=HealthStatus.DISABLED.value,
                latency_ms=outcome.latency_ms,
                error=outcome.error,
            )
            return ModelHealthCheckResult(
                model_id=model.model_id,
                healthy=outcome.healthy,
                health_status=HealthStatus.DISABLED,
                previous_status=HealthStatus.DISABLED,
                latency_ms=outcome.latency_ms,
                checked_at=checked_at,
                error=outcome.error,
            )

        target_status = self._tracker.record_outcome(
            model.model_id,
            previous_status,
            healthy=outcome.healthy,
        )
        effective_status: HealthStatus = previous_status
        if target_status is not previous_status:
            applied = await self._registry.apply_health_status(model.model_id, target_status)
            if applied is None or applied is HealthStatus.DISABLED:
                self._tracker.reset(model.model_id)
                effective_status = applied if applied is not None else previous_status
            else:
                effective_status = applied
                _logger.warning(
                    "model_health_status_changed",
                    model_id=model.model_id,
                    previous_status=previous_status.value,
                    health_status=effective_status.value,
                    latency_ms=outcome.latency_ms,
                    error=outcome.error,
                )

        return ModelHealthCheckResult(
            model_id=model.model_id,
            healthy=outcome.healthy,
            health_status=effective_status,
            previous_status=previous_status,
            latency_ms=outcome.latency_ms,
            checked_at=checked_at,
            error=outcome.error,
        )

    async def check_model(self, model_id: str) -> ModelHealthCheckResult:
        """Immediately probe a single model by ID (raises 404 NotFoundError if missing)."""
        model = await self._registry.get_model_detail(model_id)
        return await self._evaluate_model(model)

    async def run_once(self) -> list[ModelHealthCheckResult]:
        """Run one concurrent probe round over all non-disabled models in the snapshot."""
        candidates = [
            model
            for model in self._registry.list_models()
            if model.health_status is not HealthStatus.DISABLED
        ]
        if not candidates:
            return []

        sem = asyncio.Semaphore(self._concurrency)

        async def _guarded(model: ModelRecord) -> ModelHealthCheckResult:
            async with sem:
                return await self._evaluate_model(model)

        raw_results = await asyncio.gather(
            *(_guarded(model) for model in candidates),
            return_exceptions=True,
        )
        results: list[ModelHealthCheckResult] = []
        for model, item in zip(candidates, raw_results, strict=True):
            if isinstance(item, BaseException):
                _logger.warning(
                    "model_healthcheck_probe_exception",
                    model_id=model.model_id,
                    exc_type=type(item).__name__,
                )
                continue
            results.append(item)
        return results

    async def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self._interval_seconds,
                )
                break
            except asyncio.TimeoutError:
                pass
            await self.run_once()

    def start(self) -> None:
        """Start the background periodic health check task if not already running."""
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="maas-model-healthcheck")

    async def stop(self) -> None:
        """Gracefully stop and await the background periodic health check task."""
        self._stop_event.set()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
