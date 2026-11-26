"""Gateway service: tenants, cost centers, virtual key issuance, revocation, and hash lookup."""

from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.core.clock import Clock
from maas_gateway.core.errors import (
    AuthenticationError,
    InvalidRequestError,
    NotFoundError,
    RateLimitExceededError,
)
from maas_gateway.core.logging import get_logger
from maas_gateway.core.security import (
    VIRTUAL_KEY_PREFIX,
    generate_virtual_key,
    hash_virtual_key,
    mask_key_prefix,
    verify_secret_token,
)
from maas_gateway.modules.gateway.cache import VirtualKeyCache
from maas_gateway.modules.gateway.rate_limiter import (
    RateLimiter,
    RateLimitReservation,
    estimate_request_tokens,
)
from maas_gateway.modules.gateway.repository import GatewayRepository
from maas_gateway.modules.gateway.schemas import (
    AuthContext,
    CostCenterCreateRequest,
    CostCenterListResponse,
    CostCenterResponse,
    KeyStatus,
    TenantCreateRequest,
    TenantListResponse,
    TenantResponse,
    TenantStatus,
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
        auth_cache: VirtualKeyCache | None = None,
        rate_limiter: RateLimiter | None = None,
        default_rpm_limit: int | None = None,
        default_tpm_limit: int | None = None,
        on_key_revoked: Callable[[str], None] | None = None,
    ) -> None:
        self._repo = GatewayRepository(session_factory)
        self._clock = clock
        self._key_hash_salt = key_hash_salt
        self._auth_cache = auth_cache
        self._rate_limiter = rate_limiter
        self._default_rpm_limit = default_rpm_limit
        self._default_tpm_limit = default_tpm_limit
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

    async def get_tenant_safety_policy(self, tenant_id: str) -> dict[str, Any]:
        """Return a tenant's raw safety_policy JSON dict, raising 404 if tenant does not exist."""
        tenant = await self._repo.get_tenant(tenant_id)
        if tenant is None:
            raise NotFoundError(f"Tenant '{tenant_id}' not found", code="tenant_not_found")
        return dict(tenant.safety_policy)

    async def update_tenant_safety_policy(
        self,
        tenant_id: str,
        safety_policy: dict[str, Any],  # Any: validated SafetyPolicy JSON dict
    ) -> dict[str, Any]:
        """Persist a tenant's safety_policy and invalidate cached keys for that tenant."""
        updated = await self._repo.update_tenant_safety_policy(tenant_id, safety_policy)
        if updated is None:
            raise NotFoundError(f"Tenant '{tenant_id}' not found", code="tenant_not_found")
        if self._auth_cache is not None:
            self._auth_cache.invalidate_by_tenant_id(tenant_id)
        self._logger.info("tenant_safety_policy_updated", tenant_id=tenant_id)
        return dict(updated.safety_policy)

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
            budget_action=payload.budget_action,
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
        if self._auth_cache is not None:
            self._auth_cache.invalidate_by_key_id(key_id)
            self._auth_cache.invalidate_by_key_hash(key_hash)
        if self._on_key_revoked is not None:
            self._on_key_revoked(key_hash)
        self._logger.info(
            "virtual_key_revoked",
            tenant_id=revoked.tenant_id,
            key_id=revoked.id,
            key_prefix=revoked.key_prefix,
        )
        return revoked

    async def authenticate_key(self, raw_key: str) -> AuthContext:
        """Authenticate a raw virtual API key with in-memory TTL cache and expiry checks."""
        if not raw_key or not raw_key.startswith(VIRTUAL_KEY_PREFIX):
            raise AuthenticationError("Invalid API key", code="invalid_api_key")

        key_hash = hash_virtual_key(raw_key, self._key_hash_salt)
        now = self._clock.now()

        if self._auth_cache is not None:
            cached = self._auth_cache.get(key_hash)
            if cached is not None:
                if cached.expires_at is not None and cached.expires_at <= now:
                    self._auth_cache.invalidate_by_key_hash(key_hash)
                    raise AuthenticationError("Invalid API key", code="invalid_api_key")
                return cached.auth_context

        lookup = await self._repo.get_key_with_tenant_status_by_hash(key_hash)
        if lookup is None:
            raise AuthenticationError("Invalid API key", code="invalid_api_key")

        record, tenant_status, stored_hash = lookup
        if not verify_secret_token(key_hash, stored_hash):
            raise AuthenticationError("Invalid API key", code="invalid_api_key")
        if record.status is not KeyStatus.ACTIVE or tenant_status is not TenantStatus.ACTIVE:
            raise AuthenticationError("Invalid API key", code="invalid_api_key")
        if record.expires_at is not None and record.expires_at <= now:
            raise AuthenticationError("Invalid API key", code="invalid_api_key")

        auth_ctx = AuthContext(
            tenant_id=record.tenant_id,
            cost_center_id=record.cost_center_id,
            key_id=record.id,
            allowed_models=record.allowed_models,
            max_compliance_level=record.max_compliance_level,
            rpm_limit=record.rpm_limit,
            tpm_limit=record.tpm_limit,
            key_budget=record.key_budget,
            key_budget_action=record.key_budget_action,
            cost_center_monthly_budget=record.cost_center_monthly_budget,
            cost_center_limit_action=record.cost_center_limit_action,
            cost_center_alert_thresholds=record.cost_center_alert_thresholds,
            safety_policy=record.safety_policy,
        )
        if self._auth_cache is not None:
            self._auth_cache.put(key_hash, auth_ctx, record.expires_at)
        return auth_ctx

    async def get_key_by_hash(self, key_hash: str) -> VirtualKeyAuthRecord | None:
        """Lookup a virtual key auth record by salted SHA-256 hash (used by data-plane auth)."""
        return await self._repo.get_key_by_hash(key_hash)

    async def check_and_reserve_rate_limit(
        self,
        auth: AuthContext,
        *,
        messages: Sequence[Any],  # Any: ChatMessage or dict-like messages
        tools: Sequence[Any] | None = None,  # Any: optional OpenAI tool definitions
    ) -> RateLimitReservation | None:
        """Enforce virtual key RPM/TPM sliding window limits before upstream invocation."""
        if self._rate_limiter is None:
            return None

        effective_rpm = auth.rpm_limit if auth.rpm_limit is not None else self._default_rpm_limit
        effective_tpm = auth.tpm_limit if auth.tpm_limit is not None else self._default_tpm_limit
        if effective_rpm is None and effective_tpm is None:
            return None

        estimated = estimate_request_tokens(messages, tools)
        decision = await self._rate_limiter.check_and_reserve(
            key_id=auth.key_id,
            rpm_limit=effective_rpm,
            tpm_limit=effective_tpm,
            estimated_tokens=estimated,
        )
        if not decision.allowed:
            retry_after = decision.retry_after or 1
            limit_type = decision.limit_type or "rate"
            self._logger.warning(
                "rate_limit_exceeded",
                tenant_id=auth.tenant_id,
                key_id=auth.key_id,
                limit_type=limit_type,
                limit=decision.limit,
                retry_after=retry_after,
            )
            raise RateLimitExceededError(
                f"{limit_type.upper()} rate limit exceeded",
                retry_after=retry_after,
            )
        return decision.reservation

    async def record_token_usage(
        self,
        reservation: RateLimitReservation | None,
        *,
        actual_total_tokens: int,
    ) -> None:
        """Update a reserved TPM slot with actual or heuristic total tokens."""
        if self._rate_limiter is None or reservation is None:
            return
        await self._rate_limiter.record_usage(
            key_id=reservation.key_id,
            reservation_id=reservation.reservation_id,
            actual_total_tokens=actual_total_tokens,
        )

    async def release_token_reservation(
        self,
        reservation: RateLimitReservation | None,
    ) -> None:
        """Release a TPM reservation after upstream failure while keeping RPM count."""
        if self._rate_limiter is None or reservation is None:
            return
        await self._rate_limiter.release_reservation(
            key_id=reservation.key_id,
            reservation_id=reservation.reservation_id,
        )
