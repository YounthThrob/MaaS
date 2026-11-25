"""Unit tests for VirtualKeyCache TTL expiration, LRU eviction, and O(1) invalidation."""

from datetime import datetime, timedelta, timezone

from maas_gateway.modules.gateway.cache import VirtualKeyCache
from maas_gateway.modules.gateway.schemas import AuthContext, ComplianceLevel


class _MutableClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


def _ctx(key_id: str, tenant_id: str = "ten_1") -> AuthContext:
    return AuthContext(
        tenant_id=tenant_id,
        cost_center_id="cc_1",
        key_id=key_id,
        allowed_models=("*",),
        max_compliance_level=ComplianceLevel.L2_INTERNAL,
    )


def test_gw02_cache_ttl_expiration() -> None:
    """Verify entries expire deterministically once injectable clock passes TTL."""
    t0 = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
    clock = _MutableClock(t0)
    cache = VirtualKeyCache(clock, ttl_seconds=60, max_size=10)

    cache.put("hash_1", _ctx("key_1"), expires_at=None)
    assert cache.get("hash_1") is not None

    clock.current = t0 + timedelta(seconds=59)
    assert cache.get("hash_1") is not None

    clock.current = t0 + timedelta(seconds=60)
    assert cache.get("hash_1") is None
    assert len(cache) == 0


def test_gw02_cache_lru_eviction_on_max_size() -> None:
    """Verify LRU eviction removes least-recently-used key when max_size is exceeded."""
    clock = _MutableClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    cache = VirtualKeyCache(clock, ttl_seconds=60, max_size=2)

    cache.put("h1", _ctx("k1"), expires_at=None)
    cache.put("h2", _ctx("k2"), expires_at=None)
    # Touch h1 so h2 becomes least recently used
    assert cache.get("h1") is not None

    cache.put("h3", _ctx("k3"), expires_at=None)
    assert cache.get("h1") is not None
    assert cache.get("h2") is None
    assert cache.get("h3") is not None


def test_gw03_cache_invalidation_by_key_id_and_tenant_id() -> None:
    """Verify O(1) invalidation by key_id and bulk invalidation by tenant_id."""
    clock = _MutableClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    cache = VirtualKeyCache(clock, ttl_seconds=60, max_size=10)

    cache.put("h1", _ctx("k1", tenant_id="ten_a"), expires_at=None)
    cache.put("h2", _ctx("k2", tenant_id="ten_a"), expires_at=None)
    cache.put("h3", _ctx("k3", tenant_id="ten_b"), expires_at=None)

    cache.invalidate_by_key_id("k1")
    assert cache.get("h1") is None
    assert cache.get("h2") is not None

    cache.invalidate_by_tenant_id("ten_a")
    assert cache.get("h2") is None
    assert cache.get("h3") is not None

    cache.clear()
    assert len(cache) == 0
