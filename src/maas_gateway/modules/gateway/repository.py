"""Async repository for tenants, cost_centers, and virtual_keys with tenant isolation."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.modules.gateway.models import CostCenterORM, TenantORM, VirtualKeyORM
from maas_gateway.modules.gateway.schemas import (
    ComplianceLevel,
    CostCenterResponse,
    KeyStatus,
    LimitAction,
    TenantResponse,
    TenantStatus,
    VirtualKeyAuthRecord,
    VirtualKeyResponse,
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _ensure_utc_optional(dt: datetime | None) -> datetime | None:
    return _ensure_utc(dt) if dt is not None else None


def _tenant_to_dto(row: TenantORM) -> TenantResponse:
    return TenantResponse(
        id=row.id,
        name=row.name,
        default_compliance_level=ComplianceLevel(row.default_compliance_level),
        safety_policy=dict(row.safety_policy),
        status=TenantStatus(row.status),
        created_at=_ensure_utc(row.created_at),
    )


def _cost_center_to_dto(row: CostCenterORM) -> CostCenterResponse:
    return CostCenterResponse(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        monthly_budget=row.monthly_budget,
        current_spend=row.current_spend,
        limit_action=LimitAction(row.limit_action),
        alert_thresholds=list(row.alert_thresholds),
        created_at=_ensure_utc(row.created_at),
    )


def _key_to_dto(row: VirtualKeyORM) -> VirtualKeyResponse:
    return VirtualKeyResponse(
        id=row.id,
        tenant_id=row.tenant_id,
        cost_center_id=row.cost_center_id,
        name=row.name,
        key_prefix=row.key_prefix,
        allowed_models=list(row.allowed_models),
        max_compliance_level=ComplianceLevel(row.max_compliance_level),
        rpm_limit=row.rpm_limit,
        tpm_limit=row.tpm_limit,
        key_budget=row.key_budget,
        budget_action=LimitAction(row.budget_action),
        status=KeyStatus(row.status),
        expires_at=_ensure_utc_optional(row.expires_at),
        created_at=_ensure_utc(row.created_at),
    )


def _key_to_auth_record(
    row: VirtualKeyORM,
    *,
    cost_center: CostCenterORM | None = None,
    safety_policy: dict[str, Any] | None = None,
) -> VirtualKeyAuthRecord:
    return VirtualKeyAuthRecord(
        id=row.id,
        tenant_id=row.tenant_id,
        cost_center_id=row.cost_center_id,
        key_prefix=row.key_prefix,
        allowed_models=tuple(row.allowed_models),
        max_compliance_level=ComplianceLevel(row.max_compliance_level),
        rpm_limit=row.rpm_limit,
        tpm_limit=row.tpm_limit,
        key_budget=row.key_budget,
        key_budget_action=row.budget_action,
        cost_center_monthly_budget=cost_center.monthly_budget if cost_center is not None else None,
        cost_center_limit_action=(
            cost_center.limit_action if cost_center is not None else "hard_limit"
        ),
        cost_center_alert_thresholds=(
            tuple(int(t) for t in cost_center.alert_thresholds)
            if cost_center is not None
            else (80, 95)
        ),
        safety_policy=dict(safety_policy) if safety_policy else {},
        status=KeyStatus(row.status),
        expires_at=_ensure_utc_optional(row.expires_at),
    )


class GatewayRepository:
    """Data access layer for tenants, cost centers, and virtual keys."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def create_tenant(
        self,
        *,
        tenant_id: str,
        name: str,
        default_compliance_level: ComplianceLevel,
        safety_policy: dict[str, Any],  # Any: extensible JSON policy
        status: TenantStatus,
        created_at: datetime,
    ) -> TenantResponse:
        """Persist a new tenant."""
        async with self._session_factory() as session, session.begin():
            row = TenantORM(
                id=tenant_id,
                name=name,
                default_compliance_level=default_compliance_level.value,
                safety_policy=safety_policy,
                status=status.value,
                created_at=created_at,
            )
            session.add(row)
            await session.flush()
            return _tenant_to_dto(row)

    async def get_tenant(self, tenant_id: str) -> TenantResponse | None:
        """Fetch a tenant by ID."""
        async with self._session_factory() as session:
            row = await session.get(TenantORM, tenant_id)
            return _tenant_to_dto(row) if row is not None else None

    async def update_tenant_safety_policy(
        self,
        tenant_id: str,
        safety_policy: dict[str, Any],  # Any: extensible JSON policy
    ) -> TenantResponse | None:
        """Update and return a tenant's safety_policy JSON column."""
        async with self._session_factory() as session, session.begin():
            row = await session.get(TenantORM, tenant_id)
            if row is None:
                return None
            row.safety_policy = dict(safety_policy)
            await session.flush()
            return _tenant_to_dto(row)

    async def list_tenants(
        self,
        *,
        limit: int,
        cursor: tuple[datetime, str] | None = None,
    ) -> tuple[list[TenantResponse], bool]:
        """List tenants ordered by (created_at DESC, id DESC) with keyset cursor."""
        async with self._session_factory() as session:
            stmt = select(TenantORM)
            if cursor is not None:
                c_dt, c_id = cursor
                stmt = stmt.where(
                    or_(
                        TenantORM.created_at < c_dt,
                        and_(TenantORM.created_at == c_dt, TenantORM.id < c_id),
                    )
                )
            stmt = stmt.order_by(TenantORM.created_at.desc(), TenantORM.id.desc()).limit(limit + 1)
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > limit
            return [_tenant_to_dto(r) for r in rows[:limit]], has_more

    async def create_cost_center(
        self,
        *,
        cost_center_id: str,
        tenant_id: str,
        name: str,
        monthly_budget: Decimal | None,
        limit_action: LimitAction,
        alert_thresholds: list[int],
        created_at: datetime,
    ) -> CostCenterResponse:
        """Persist a new cost center scoped to tenant_id."""
        async with self._session_factory() as session, session.begin():
            row = CostCenterORM(
                id=cost_center_id,
                tenant_id=tenant_id,
                name=name,
                monthly_budget=monthly_budget,
                current_spend=Decimal("0"),
                limit_action=limit_action.value,
                alert_thresholds=alert_thresholds,
                created_at=created_at,
            )
            session.add(row)
            await session.flush()
            return _cost_center_to_dto(row)

    async def get_cost_center(self, cost_center_id: str) -> CostCenterResponse | None:
        """Fetch a cost center by ID."""
        async with self._session_factory() as session:
            row = await session.get(CostCenterORM, cost_center_id)
            return _cost_center_to_dto(row) if row is not None else None

    async def list_cost_centers(
        self,
        *,
        limit: int,
        tenant_id: str | None = None,
        cursor: tuple[datetime, str] | None = None,
    ) -> tuple[list[CostCenterResponse], bool]:
        """List cost centers with optional tenant_id isolation and keyset cursor."""
        async with self._session_factory() as session:
            stmt = select(CostCenterORM)
            if tenant_id is not None:
                stmt = stmt.where(CostCenterORM.tenant_id == tenant_id)
            if cursor is not None:
                c_dt, c_id = cursor
                stmt = stmt.where(
                    or_(
                        CostCenterORM.created_at < c_dt,
                        and_(CostCenterORM.created_at == c_dt, CostCenterORM.id < c_id),
                    )
                )
            stmt = stmt.order_by(
                CostCenterORM.created_at.desc(),
                CostCenterORM.id.desc(),
            ).limit(limit + 1)
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > limit
            return [_cost_center_to_dto(r) for r in rows[:limit]], has_more

    async def create_virtual_key(
        self,
        *,
        key_id: str,
        tenant_id: str,
        cost_center_id: str,
        name: str | None,
        key_hash: str,
        key_prefix: str,
        allowed_models: list[str],
        max_compliance_level: ComplianceLevel,
        rpm_limit: int | None,
        tpm_limit: int | None,
        key_budget: Decimal | None,
        budget_action: LimitAction = LimitAction.HARD_LIMIT,
        expires_at: datetime | None,
        created_at: datetime,
    ) -> VirtualKeyResponse:
        """Persist a new virtual key storing only salted hash and masked prefix."""
        async with self._session_factory() as session, session.begin():
            row = VirtualKeyORM(
                id=key_id,
                tenant_id=tenant_id,
                cost_center_id=cost_center_id,
                name=name,
                key_hash=key_hash,
                key_prefix=key_prefix,
                allowed_models=allowed_models,
                max_compliance_level=max_compliance_level.value,
                rpm_limit=rpm_limit,
                tpm_limit=tpm_limit,
                key_budget=key_budget,
                budget_action=budget_action.value,
                status=KeyStatus.ACTIVE.value,
                expires_at=expires_at,
                created_at=created_at,
            )
            session.add(row)
            await session.flush()
            return _key_to_dto(row)

    async def list_virtual_keys(
        self,
        *,
        limit: int,
        tenant_id: str | None = None,
        cost_center_id: str | None = None,
        cursor: tuple[datetime, str] | None = None,
    ) -> tuple[list[VirtualKeyResponse], bool]:
        """List masked virtual keys with tenant/cost-center filtering and keyset cursor."""
        async with self._session_factory() as session:
            stmt = select(VirtualKeyORM)
            if tenant_id is not None:
                stmt = stmt.where(VirtualKeyORM.tenant_id == tenant_id)
            if cost_center_id is not None:
                stmt = stmt.where(VirtualKeyORM.cost_center_id == cost_center_id)
            if cursor is not None:
                c_dt, c_id = cursor
                stmt = stmt.where(
                    or_(
                        VirtualKeyORM.created_at < c_dt,
                        and_(VirtualKeyORM.created_at == c_dt, VirtualKeyORM.id < c_id),
                    )
                )
            stmt = stmt.order_by(
                VirtualKeyORM.created_at.desc(),
                VirtualKeyORM.id.desc(),
            ).limit(limit + 1)
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > limit
            return [_key_to_dto(r) for r in rows[:limit]], has_more

    async def get_key_by_hash(self, key_hash: str) -> VirtualKeyAuthRecord | None:
        """Fetch an immutable auth record by unique key_hash (for data-plane auth)."""
        async with self._session_factory() as session:
            stmt = select(VirtualKeyORM).where(VirtualKeyORM.key_hash == key_hash)
            row = (await session.execute(stmt)).scalar_one_or_none()
            return _key_to_auth_record(row) if row is not None else None

    async def get_key_with_tenant_status_by_hash(
        self,
        key_hash: str,
    ) -> tuple[VirtualKeyAuthRecord, TenantStatus, str] | None:
        """Fetch a key record joined with tenant status, cost center budget, and stored hash."""
        async with self._session_factory() as session:
            stmt = (
                select(VirtualKeyORM, TenantORM.status, TenantORM.safety_policy, CostCenterORM)
                .join(TenantORM, VirtualKeyORM.tenant_id == TenantORM.id)
                .join(CostCenterORM, VirtualKeyORM.cost_center_id == CostCenterORM.id)
                .where(VirtualKeyORM.key_hash == key_hash)
            )
            result = (await session.execute(stmt)).one_or_none()
            if result is None:
                return None
            key_row, tenant_status, tenant_safety_policy, cost_center_row = result
            return (
                _key_to_auth_record(
                    key_row,
                    cost_center=cost_center_row,
                    safety_policy=tenant_safety_policy,
                ),
                TenantStatus(tenant_status),
                key_row.key_hash,
            )

    async def revoke_key(self, key_id: str) -> tuple[VirtualKeyResponse, str] | None:
        """Idempotently set key status to revoked; returns (dto, key_hash) or None if missing."""
        async with self._session_factory() as session, session.begin():
            row = await session.get(VirtualKeyORM, key_id)
            if row is None:
                return None
            row.status = KeyStatus.REVOKED.value
            await session.flush()
            return _key_to_dto(row), row.key_hash
