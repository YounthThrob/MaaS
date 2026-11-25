"""Gateway service: tenants, cost centers, virtual key issuance, revocation, and hash lookup."""

from collections.abc import Callable
from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.core.clock import Clock
from maas_gateway.core.errors import InvalidRequestError, NotFoundError
from maas_gateway.core.logging import get_logger
from maas_gateway.core.security import generate_virtual_key, hash_virtual_key, mask_key_prefix
from maas_gateway.modules.gateway.repository import GatewayRepository
from maas_gateway.modules.gateway.schemas import (
    CostCenterCreateRequest,
    CostCenterListResponse,
    CostCenterResponse,
    TenantCreateRequest,
    TenantListResponse,
    TenantResponse,
    VirtualKeyAuthRecord,
    VirtualKeyCreateRequest,
    VirtualKeyIssuedResponse,
    VirtualKeyListResponse,
    VirtualKeyResponse,
    decode_created_id_cursor,
    encode_created_id_cursor,
)


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class GatewayService:
    """Public entrypoint for multi-tenant organization and virtual key management."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
        key_hash_salt: str,
        *,
        on_key_revoked: Callable[[str], None] | None = None,
    ) -> None:
        self._repo = GatewayRepository(session_factory)
        self._clock = clock
        self._key_hash_salt = key_hash_salt
        self._on_key_revoked = on_key_revoked
        self._logger = get_logger("maas_gateway.gateway")

    def set_on_key_revoked(self, callback: Callable[[str], None] | None) -> None:
        """Register or replace an invalidation callback invoked with key_hash upon revocation."""
        self._on_key_revoked = callback

    async def create_tenant(self, payload: TenantCreateRequest) -> TenantResponse:
        """Create a tenant with ten_ prefixed ID."""
        tenant_id = f"ten_{uuid4().hex}"
        created = await self._repo.create_tenant(
            tenant_id=tenant_id,
            name=payload.name,
            default_compliance_level=payload.default_compliance_level,
            safety_policy=payload.safety_policy,
            status=payload.status,
            created_at=self._clock.now(),
        )
        self._logger.info("tenant_created", tenant_id=created.id)
        return created

    async def list_tenants(
        self,
        *,
        limit: int = 20,
        cursor: str | None = None,
    ) -> TenantListResponse:
        """Return cursor-paginated tenants."""
        decoded = decode_created_id_cursor(cursor) if cursor is not None else None
        items, has_more = await self._repo.list_tenants(limit=limit, cursor=decoded)
        next_cursor = (
            encode_created_id_cursor(items[-1].created_at, items[-1].id)
            if has_more and items
            else None
        )
        return TenantListResponse(data=items, next_cursor=next_cursor, has_more=has_more)

    async def create_cost_center(self, payload: CostCenterCreateRequest) -> CostCenterResponse:
        """Create a cost center after verifying its parent tenant exists."""
        tenant = await self._repo.get_tenant(payload.tenant_id)
        if tenant is None:
            raise NotFoundError(
                f"Tenant '{payload.tenant_id}' not found",
                code="tenant_not_found",
            )
        cost_center_id = f"cc_{uuid4().hex}"
        created = await self._repo.create_cost_center(
            cost_center_id=cost_center_id,
            tenant_id=payload.tenant_id,
            name=payload.name,
            monthly_budget=payload.monthly_budget,
            limit_action=payload.limit_action,
            alert_thresholds=payload.alert_thresholds,
            created_at=self._clock.now(),
        )
        self._logger.info(
            "cost_center_created",
            tenant_id=created.tenant_id,
            cost_center_id=created.id,
        )
        return created

    async def list_cost_centers(
        self,
        *,
        limit: int = 20,
        tenant_id: str | None = None,
        cursor: str | None = None,
    ) -> CostCenterListResponse:
        """Return cursor-paginated cost centers optionally filtered by tenant_id."""
        decoded = decode_created_id_cursor(cursor) if cursor is not None else None
        items, has_more = await self._repo.list_cost_centers(
            limit=limit,
            tenant_id=tenant_id,
            cursor=decoded,
        )
        next_cursor = (
            encode_created_id_cursor(items[-1].created_at, items[-1].id)
            if has_more and items
            else None
        )
        return CostCenterListResponse(data=items, next_cursor=next_cursor, has_more=has_more)

    def _validate_key_config(self, payload: VirtualKeyCreateRequest, now: datetime) -> None:
        if not payload.allowed_models or any(not m.strip() for m in payload.allowed_models):
            raise InvalidRequestError(
                "allowed_models must be a non-empty list of model IDs or ['*']",
                code="invalid_key_config",
                param="allowed_models",
            )
        if payload.rpm_limit is not None and payload.rpm_limit <= 0:
            raise InvalidRequestError(
                "rpm_limit must be greater than 0",
                code="invalid_key_config",
                param="rpm_limit",
            )
        if payload.tpm_limit is not None and payload.tpm_limit <= 0:
            raise InvalidRequestError(
                "tpm_limit must be greater than 0",
                code="invalid_key_config",
                param="tpm_limit",
            )
        if payload.key_budget is not None and payload.key_budget < Decimal("0"):
            raise InvalidRequestError(
                "key_budget must be greater than or equal to 0",
                code="invalid_key_config",
                param="key_budget",
            )
        if payload.expires_at is not None and _normalize_utc(payload.expires_at) <= now:
            raise InvalidRequestError(
                "expires_at must be in the future",
                code="invalid_key_config",
                param="expires_at",
            )

    async def issue_virtual_key(
        self,
        payload: VirtualKeyCreateRequest,
    ) -> VirtualKeyIssuedResponse:
        """Validate tenant/cost-center ownership and issue a new virtual key (GW-02, GW-03)."""
        now = self._clock.now()
        self._validate_key_config(payload, now)

        tenant = await self._repo.get_tenant(payload.tenant_id)
        if tenant is None:
            raise NotFoundError(
                f"Tenant '{payload.tenant_id}' not found",
                code="tenant_not_found",
            )

        cost_center = await self._repo.get_cost_center(payload.cost_center_id)
        if cost_center is None:
            raise NotFoundError(
                f"Cost center '{payload.cost_center_id}' not found",
                code="cost_center_not_found",
            )
        if cost_center.tenant_id != payload.tenant_id:
            raise InvalidRequestError(
                "Cost center does not belong to the specified tenant",
                code="cost_center_tenant_mismatch",
                param="cost_center_id",
            )

        plaintext = generate_virtual_key()
        key_hash = hash_virtual_key(plaintext, self._key_hash_salt)
        key_prefix = mask_key_prefix(plaintext)
        key_id = f"key_{uuid4().hex}"
        max_compliance = payload.max_compliance_level or tenant.default_compliance_level
        expires_at = _normalize_utc(payload.expires_at) if payload.expires_at is not None else None

        created = await self._repo.create_virtual_key(
            key_id=key_id,
            tenant_id=payload.tenant_id,
            cost_center_id=payload.cost_center_id,
            name=payload.name,
            key_hash=key_hash,
            key_prefix=key_prefix,
            allowed_models=list(payload.allowed_models),
            max_compliance_level=max_compliance,
            rpm_limit=payload.rpm_limit,
            tpm_limit=payload.tpm_limit,
            key_budget=payload.key_budget,
            expires_at=expires_at,
            created_at=now,
        )
        self._logger.info(
            "virtual_key_issued",
            tenant_id=created.tenant_id,
            cost_center_id=created.cost_center_id,
            key_id=created.id,
            key_prefix=created.key_prefix,
        )
        return VirtualKeyIssuedResponse(**created.model_dump(), api_key=plaintext)

    async def list_virtual_keys(
        self,
        *,
        limit: int = 20,
        tenant_id: str | None = None,
        cost_center_id: str | None = None,
        cursor: str | None = None,
    ) -> VirtualKeyListResponse:
        """Return cursor-paginated masked virtual keys."""
        decoded = decode_created_id_cursor(cursor) if cursor is not None else None
        items, has_more = await self._repo.list_virtual_keys(
            limit=limit,
            tenant_id=tenant_id,
            cost_center_id=cost_center_id,
            cursor=decoded,
        )
        next_cursor = (
            encode_created_id_cursor(items[-1].created_at, items[-1].id)
            if has_more and items
            else None
        )
        return VirtualKeyListResponse(data=items, next_cursor=next_cursor, has_more=has_more)

    async def revoke_virtual_key(self, key_id: str) -> VirtualKeyResponse:
        """Idempotently revoke a virtual key and invoke optional cache-invalidation hook."""
        result = await self._repo.revoke_key(key_id)
        if result is None:
            raise NotFoundError(
                f"Virtual key '{key_id}' not found",
                code="key_not_found",
            )
        revoked, key_hash = result
        if self._on_key_revoked is not None:
            self._on_key_revoked(key_hash)
        self._logger.info(
            "virtual_key_revoked",
            tenant_id=revoked.tenant_id,
            key_id=revoked.id,
            key_prefix=revoked.key_prefix,
        )
        return revoked

    async def get_key_by_hash(self, key_hash: str) -> VirtualKeyAuthRecord | None:
        """Lookup a virtual key auth record by salted SHA-256 hash (used by data-plane auth)."""
        return await self._repo.get_key_by_hash(key_hash)
