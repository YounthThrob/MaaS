"""Unit tests for InMemorySlidingWindowRateLimiter and heuristic token estimator (GW-04)."""

import asyncio
from datetime import datetime, timedelta, timezone

from maas_gateway.modules.gateway.rate_limiter import (
    InMemorySlidingWindowRateLimiter,
    estimate_request_tokens,
    estimate_text_tokens,
)


class _FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


async def test_gw04_rpm_window_recovers_after_60s() -> None:
    """GW-04: Exact 60s sliding window blocks 3rd request at t=20s and recovers at t=61s."""
    clock = _FakeClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    limiter = InMemorySlidingWindowRateLimiter(clock, window_seconds=60)

    d1 = await limiter.check_and_reserve(
        key_id="k1", rpm_limit=2, tpm_limit=None, estimated_tokens=1
    )
    assert d1.allowed is True

    clock.advance(10)
    d2 = await limiter.check_and_reserve(
        key_id="k1", rpm_limit=2, tpm_limit=None, estimated_tokens=1
    )
    assert d2.allowed is True

    clock.advance(10)  # t=20s
    d3 = await limiter.check_and_reserve(
        key_id="k1", rpm_limit=2, tpm_limit=None, estimated_tokens=1
    )
    assert d3.allowed is False
    assert d3.limit_type == "rpm"
    assert d3.retry_after == 40

    clock.advance(41)  # t=61s -> t=0s entry expired
    d4 = await limiter.check_and_reserve(
        key_id="k1", rpm_limit=2, tpm_limit=None, estimated_tokens=1
    )
    assert d4.allowed is True


async def test_gw04_concurrent_reservations_respect_atomic_rpm_limit() -> None:
    """GW-04: Concurrent check_and_reserve calls never exceed rpm_limit."""
    clock = _FakeClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    limiter = InMemorySlidingWindowRateLimiter(clock, window_seconds=60)

    decisions = await asyncio.gather(
        *[
            limiter.check_and_reserve(
                key_id="k-conc", rpm_limit=5, tpm_limit=None, estimated_tokens=1
            )
            for _ in range(12)
        ]
    )
    assert sum(1 for d in decisions if d.allowed) == 5
    assert sum(1 for d in decisions if not d.allowed) == 7


async def test_gw04_tpm_reservation_correction_and_release() -> None:
    """GW-04: TPM pre-reservation updates on record_usage and rolls back on release_reservation."""
    clock = _FakeClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    limiter = InMemorySlidingWindowRateLimiter(clock, window_seconds=60)

    # First request reserves 10, completes with actual 95
    d1 = await limiter.check_and_reserve(
        key_id="k-tpm", rpm_limit=10, tpm_limit=100, estimated_tokens=10
    )
    assert d1.allowed is True and d1.reservation is not None
    await limiter.record_usage(
        key_id="k-tpm",
        reservation_id=d1.reservation.reservation_id,
        actual_total_tokens=95,
    )

    # Next request needing 10 exceeds 100 -> rejected without burning RPM
    d2 = await limiter.check_and_reserve(
        key_id="k-tpm", rpm_limit=10, tpm_limit=100, estimated_tokens=10
    )
    assert d2.allowed is False
    assert d2.limit_type == "tpm"
    assert d2.retry_after is not None and d2.retry_after >= 1

    # Release d1 reservation (simulating failure rollback) -> capacity restored
    await limiter.release_reservation(
        key_id="k-tpm",
        reservation_id=d1.reservation.reservation_id,
    )
    d3 = await limiter.check_and_reserve(
        key_id="k-tpm", rpm_limit=10, tpm_limit=100, estimated_tokens=10
    )
    assert d3.allowed is True


async def test_gw04_isolation_across_keys_and_token_estimation() -> None:
    """GW-04: Keys are strictly isolated and heuristic estimator handles ASCII + CJK + tools."""
    clock = _FakeClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    limiter = InMemorySlidingWindowRateLimiter(clock, window_seconds=60)

    assert (
        await limiter.check_and_reserve(
            key_id="ka", rpm_limit=1, tpm_limit=None, estimated_tokens=1
        )
    ).allowed is True
    assert (
        await limiter.check_and_reserve(
            key_id="ka", rpm_limit=1, tpm_limit=None, estimated_tokens=1
        )
    ).allowed is False
    assert (
        await limiter.check_and_reserve(
            key_id="kb", rpm_limit=1, tpm_limit=None, estimated_tokens=1
        )
    ).allowed is True

    assert estimate_text_tokens("") == 0
    assert estimate_text_tokens("abcd") == 1
    assert estimate_text_tokens("你好世界") == 3
    req_est = estimate_request_tokens(
        [{"role": "user", "content": "Hello 世界"}],
        tools=[{"type": "function", "function": {"name": "get_weather"}}],
    )
    assert req_est > 5
