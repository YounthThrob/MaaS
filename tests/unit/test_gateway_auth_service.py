"""Unit tests for GatewayService.authenticate_key and revocation cache invalidation (GW-02/03)."""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from maas_gateway.core.errors import AuthenticationError
from maas_gateway.core.security import hash_virtual_key
from maas_gateway.modules.gateway.cache import VirtualKeyCache
from maas_gateway.modules.gateway.schemas import (
    ComplianceLevel,
    KeyStatus,
    TenantStatus,
    VirtualKeyAuthRecord,
    VirtualKeyResponse,
)
from maas_gateway.modules.gateway.service import GatewayService

SALT = "unit-test-salt"


class _MutableClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


class _FakeGatewayRepo:
    def __init__(self) -> None:
        self.records: dict[str, tuple[VirtualKeyAuthRecord, TenantStatus]] = {}
        self.lookup_calls = 0

    def add(self, key_hash: str, record: VirtualKeyAuthRecord, tenant_status: TenantStatus) -> None:
        self.records[key_hash] = (record, tenant_status)

    async def get_key_with_tenant_status_by_hash(
        self,
        key_hash: str,
    ) -> tuple[VirtualKeyAuthRecord, TenantStatus, str] | None:
        self.lookup_calls += 1
        item = self.records.get(key_hash)
        if item is None:
            return None
        record, tenant_status = item
        return record, tenant_status, key_hash

    async def revoke_key(self, key_id: str) -> tuple[VirtualKeyResponse, str] | None:
        for kh, (rec, t_status) in list(self.records.items()):
            if rec.id == key_id:
                revoked_rec = rec.model_copy(update={"status": KeyStatus.REVOKED})
                self.records[kh] = (revoked_rec, t_status)
                dto = VirtualKeyResponse(
                    id=rec.id,
                    tenant_id=rec.tenant_id,
                    cost_center_id=rec.cost_center_id,
                    name=None,
                    key_prefix=rec.key_prefix,
                    allowed_models=list(rec.allowed_models),
                    max_compliance_level=rec.max_compliance_level,
                    rpm_limit=rec.rpm_limit,
                    tpm_limit=rec.tpm_limit,
                    key_budget=rec.key_budget,
                    status=KeyStatus.REVOKED,
                    expires_at=rec.expires_at,
                    created_at=datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc),
                )
                return dto, kh
        return None


def _make_service(
    clock: _MutableClock,
) -> tuple[GatewayService, _FakeGatewayRepo, VirtualKeyCache]:
    cache = VirtualKeyCache(clock, ttl_seconds=60, max_size=100)
    fake_repo = _FakeGatewayRepo()
    dummy_sf: Any = None  # Any: replaced with fake repo for pure unit testing
    service = GatewayService(dummy_sf, clock, SALT, auth_cache=cache)
    service._repo = fake_repo  # type: ignore[assignment]
    return service, fake_repo, cache


def _record(
    key_id: str = "key_1",
    *,
    status: KeyStatus = KeyStatus.ACTIVE,
    expires_at: datetime | None = None,
) -> VirtualKeyAuthRecord:
    return VirtualKeyAuthRecord(
        id=key_id,
        tenant_id="ten_1",
        cost_center_id="cc_1",
        key_prefix="sk-maas-1234...",
        allowed_models=("qwen-14b-private",),
        max_compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
        rpm_limit=60,
        tpm_limit=10000,
        key_budget=None,
        status=status,
        expires_at=expires_at,
    )


async def test_gw02_unknown_virtual_key_returns_401_without_plaintext_leak() -> None:
    """GW-02: Unknown or bad-prefix virtual key raises 401 invalid_api_key without leaking key."""
    clock = _MutableClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    service, repo, _ = _make_service(clock)

    bad_key = "sk-maas-invalid000000000000000000000000"
    with pytest.raises(AuthenticationError) as exc_info:
        await service.authenticate_key(bad_key)
    assert exc_info.value.http_status == 401
    assert exc_info.value.code == "invalid_api_key"
    assert bad_key not in str(exc_info.value)
    assert repo.lookup_calls == 1

    # Non sk-maas- prefix fails fast without hitting repo
    with pytest.raises(AuthenticationError) as fast_exc:
        await service.authenticate_key("sk-openai-not-ours")
    assert fast_exc.value.http_status == 401
    assert repo.lookup_calls == 1


async def test_gw03_revoked_virtual_key_invalidates_cache_immediately() -> None:
    """GW-03: Cached active key is immediately rejected after revoke_virtual_key."""
    t0 = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
    clock = _MutableClock(t0)
    service, repo, _ = _make_service(clock)

    raw_key = "sk-maas-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    key_hash = hash_virtual_key(raw_key, SALT)
    repo.add(key_hash, _record("key_active"), TenantStatus.ACTIVE)

    ctx1 = await service.authenticate_key(raw_key)
    assert ctx1.key_id == "key_active"
    assert repo.lookup_calls == 1

    # Second call hits cache (no DB lookup)
    ctx2 = await service.authenticate_key(raw_key)
    assert ctx2.key_id == "key_active"
    assert repo.lookup_calls == 1

    # Revoke invalidates cache immediately
    await service.revoke_virtual_key("key_active")
    with pytest.raises(AuthenticationError) as exc_info:
        await service.authenticate_key(raw_key)
    assert exc_info.value.http_status == 401
    assert exc_info.value.code == "invalid_api_key"


async def test_gw03_expired_virtual_key_returns_401() -> None:
    """GW-03: Key that expires while still inside cache TTL is rejected on next call."""
    t0 = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
    clock = _MutableClock(t0)
    service, repo, _ = _make_service(clock)

    raw_key = "sk-maas-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    key_hash = hash_virtual_key(raw_key, SALT)
    repo.add(
        key_hash,
        _record("key_exp", expires_at=t0 + timedelta(seconds=10)),
        TenantStatus.ACTIVE,
    )

    assert (await service.authenticate_key(raw_key)).key_id == "key_exp"

    # Advance clock past key expiry (still within 60s cache TTL)
    clock.current = t0 + timedelta(seconds=10)
    with pytest.raises(AuthenticationError) as exc_info:
        await service.authenticate_key(raw_key)
    assert exc_info.value.http_status == 401
    assert exc_info.value.code == "invalid_api_key"


async def test_gw03_inactive_tenant_virtual_key_returns_401() -> None:
    """GW-03: Active key belonging to a disabled tenant is rejected with 401."""
    clock = _MutableClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    service, repo, _ = _make_service(clock)

    raw_key = "sk-maas-cccccccccccccccccccccccccccccccc"
    key_hash = hash_virtual_key(raw_key, SALT)
    repo.add(key_hash, _record("key_disabled_ten"), TenantStatus.DISABLED)

    with pytest.raises(AuthenticationError) as exc_info:
        await service.authenticate_key(raw_key)
    assert exc_info.value.http_status == 401
    assert exc_info.value.code == "invalid_api_key"
