"""Unit tests for distributed RedisSlidingWindowRateLimiter (GW-04 production)."""

from datetime import datetime, timedelta, timezone
from typing import Any

import fakeredis
import fakeredis.aioredis
import pytest

from maas_gateway.modules.gateway import RedisSlidingWindowRateLimiter


class _MutableClock:
    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)


@pytest.mark.asyncio
async def test_gw04_redis_two_instances_share_rpm_window_and_release_after_expiry() -> None:
    """GW-04: Two RedisSlidingWindowRateLimiter instances share exact RPM quota via Redis."""
    server = fakeredis.FakeServer()
    client_a = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
    client_b = fakeredis.aioredis.FakeRedis(server=server, decode_responses=True)
    clock = _MutableClock(datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc))

    limiter_a = RedisSlidingWindowRateLimiter(client_a, clock, window_seconds=60)
    limiter_b = RedisSlidingWindowRateLimiter(client_b, clock, window_seconds=60)

    r1 = await limiter_a.check_and_reserve(
        key_id="key_1", rpm_limit=3, tpm_limit=None, estimated_tokens=10
    )
    r2 = await limiter_a.check_and_reserve(
        key_id="key_1", rpm_limit=3, tpm_limit=None, estimated_tokens=10
    )
    r3 = await limiter_b.check_and_reserve(
        key_id="key_1", rpm_limit=3, tpm_limit=None, estimated_tokens=10
    )
    assert r1.allowed and r2.allowed and r3.allowed

    r4 = await limiter_b.check_and_reserve(
        key_id="key_1", rpm_limit=3, tpm_limit=None, estimated_tokens=10
    )
    assert not r4.allowed
    assert r4.limit_type == "rpm"
    assert r4.retry_after is not None and r4.retry_after >= 1

    # Advance past 60s window -> quota frees up
    clock.advance(61)
    r5 = await limiter_a.check_and_reserve(
        key_id="key_1", rpm_limit=3, tpm_limit=None, estimated_tokens=10
    )
    assert r5.allowed

    await client_a.aclose()
    await client_b.aclose()


@pytest.mark.asyncio
async def test_gw04_redis_tpm_accounting_and_release_reservation() -> None:
    """GW-04: TPM limit enforces recorded usage and releases failed upstream reservations."""
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    clock = _MutableClock(datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc))
    limiter = RedisSlidingWindowRateLimiter(client, clock, window_seconds=60)

    d1 = await limiter.check_and_reserve(
        key_id="key_tpm", rpm_limit=None, tpm_limit=100, estimated_tokens=20
    )
    assert d1.allowed and d1.reservation is not None
    await limiter.record_usage(
        key_id="key_tpm",
        reservation_id=d1.reservation.reservation_id,
        actual_total_tokens=90,
    )

    d2 = await limiter.check_and_reserve(
        key_id="key_tpm", rpm_limit=None, tpm_limit=100, estimated_tokens=20
    )
    assert not d2.allowed
    assert d2.limit_type == "tpm"
    assert d2.retry_after is not None and d2.retry_after >= 1

    # Release first reservation -> 20 tokens now fits
    await limiter.release_reservation(
        key_id="key_tpm",
        reservation_id=d1.reservation.reservation_id,
    )
    d3 = await limiter.check_and_reserve(
        key_id="key_tpm", rpm_limit=None, tpm_limit=100, estimated_tokens=20
    )
    assert d3.allowed
    await client.aclose()


@pytest.mark.asyncio
async def test_gw04_redis_lua_eval_path_decodes_atomic_responses() -> None:
    """GW-04: Verifies atomic Lua eval() call path returns allowed and retry_after cleanly."""

    class _MockLuaRedis:
        def __init__(self) -> None:
            self.calls: list[tuple[Any, ...]] = []
            self.responses: list[list[Any]] = [
                [1, 0, ""],
                [0, 12500, "rpm"],
            ]

        async def eval(self, script: str, numkeys: int, *args: Any) -> Any:
            self.calls.append((numkeys, args))
            if self.responses:
                return self.responses.pop(0)
            return 1

    mock_redis = _MockLuaRedis()
    clock = _MutableClock(datetime(2026, 11, 26, 12, 0, 0, tzinfo=timezone.utc))
    limiter = RedisSlidingWindowRateLimiter(mock_redis, clock, window_seconds=60)

    ok = await limiter.check_and_reserve(
        key_id="key_lua", rpm_limit=5, tpm_limit=1000, estimated_tokens=10
    )
    assert ok.allowed and ok.reservation is not None
    denied = await limiter.check_and_reserve(
        key_id="key_lua", rpm_limit=5, tpm_limit=1000, estimated_tokens=10
    )
    assert not denied.allowed
    assert denied.limit_type == "rpm"
    assert denied.retry_after == 13
    await limiter.record_usage(
        key_id="key_lua",
        reservation_id=ok.reservation.reservation_id,
        actual_total_tokens=42,
    )
    await limiter.release_reservation(
        key_id="key_lua",
        reservation_id=ok.reservation.reservation_id,
    )
    assert len(mock_redis.calls) == 4
