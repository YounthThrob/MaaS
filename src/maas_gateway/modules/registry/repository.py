"""Async repository for model_registry persistence (internal to registry module)."""

from collections.abc import Sequence
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.core.clock import Clock
from maas_gateway.modules.registry.models import ModelRegistryORM
from maas_gateway.modules.registry.schemas import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)


def _ensure_utc(dt: datetime) -> datetime:
    """Ensure datetime read from SQLite or PostgreSQL is timezone-aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _orm_to_record(row: ModelRegistryORM) -> ModelRecord:
    """Convert an ORM row into an immutable ModelRecord DTO."""
    return ModelRecord(
        model_id=row.model_id,
        provider=ProviderType(row.provider),
        upstream_model=row.upstream_model,
        api_base=row.api_base,
        api_key_ref=row.api_key_ref,
        context_window=row.context_window,
        max_output_tokens=row.max_output_tokens,
        capabilities=ModelCapabilities.model_validate(row.capabilities),
        quality_tier=row.quality_tier,
        baseline_ttft_ms=row.baseline_ttft_ms,
        input_price_per_1m=row.input_price_per_1m,
        output_price_per_1m=row.output_price_per_1m,
        currency=row.currency,
        deployment_region=row.deployment_region,
        deployment_type=DeploymentType(row.deployment_type),
        compliance_level=ComplianceLevel(row.compliance_level),
        health_status=HealthStatus(row.health_status),
        created_at=_ensure_utc(row.created_at),
        updated_at=_ensure_utc(row.updated_at),
    )


def _apply_record_fields(row: ModelRegistryORM, record: ModelRecord, now: datetime) -> None:
    """Update mutable configuration columns on an ORM row."""
    row.provider = record.provider.value
    row.upstream_model = record.upstream_model
    row.api_base = record.api_base
    row.api_key_ref = record.api_key_ref
    row.context_window = record.context_window
    row.max_output_tokens = record.max_output_tokens
    row.capabilities = record.capabilities.model_dump()
    row.quality_tier = record.quality_tier
    row.baseline_ttft_ms = record.baseline_ttft_ms
    row.input_price_per_1m = record.input_price_per_1m
    row.output_price_per_1m = record.output_price_per_1m
    row.currency = record.currency
    row.deployment_region = record.deployment_region
    row.deployment_type = record.deployment_type.value
    row.compliance_level = record.compliance_level.value
    row.health_status = record.health_status.value
    row.updated_at = now


class RegistryRepository:
    """Data access layer for model_registry."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock

    async def upsert_many(self, records: Sequence[ModelRecord]) -> list[ModelRecord]:
        """Idempotently upsert models in one transaction without deleting unlisted rows."""
        now = self._clock.now()
        async with self._session_factory() as session, session.begin():
            model_ids = [r.model_id for r in records]
            existing_map: dict[str, ModelRegistryORM] = {}
            if model_ids:
                stmt = select(ModelRegistryORM).where(ModelRegistryORM.model_id.in_(model_ids))
                result = await session.execute(stmt)
                existing_map = {row.model_id: row for row in result.scalars().all()}

            for record in records:
                existing = existing_map.get(record.model_id)
                if existing is not None:
                    _apply_record_fields(existing, record, now)
                else:
                    row = ModelRegistryORM(
                        model_id=record.model_id,
                        created_at=now,
                    )
                    _apply_record_fields(row, record, now)
                    session.add(row)

            await session.flush()
            all_stmt = select(ModelRegistryORM).order_by(ModelRegistryORM.model_id.asc())
            all_rows = (await session.execute(all_stmt)).scalars().all()
            return [_orm_to_record(row) for row in all_rows]

    async def list_all(self) -> list[ModelRecord]:
        """Return all persisted models ordered by model_id."""
        async with self._session_factory() as session:
            stmt = select(ModelRegistryORM).order_by(ModelRegistryORM.model_id.asc())
            rows = (await session.execute(stmt)).scalars().all()
            return [_orm_to_record(row) for row in rows]

    async def get_by_id(self, model_id: str) -> ModelRecord | None:
        """Fetch a single model by primary key."""
        async with self._session_factory() as session:
            row = await session.get(ModelRegistryORM, model_id)
            return _orm_to_record(row) if row is not None else None

    async def create(self, record: ModelRecord) -> ModelRecord:
        """Insert a new model record and return the persisted DTO."""
        now = self._clock.now()
        async with self._session_factory() as session, session.begin():
            row = ModelRegistryORM(model_id=record.model_id, created_at=now)
            _apply_record_fields(row, record, now)
            session.add(row)
            await session.flush()
            return _orm_to_record(row)

    async def update(self, model_id: str, record: ModelRecord) -> ModelRecord | None:
        """Update an existing model record in place, preserving created_at."""
        now = self._clock.now()
        async with self._session_factory() as session, session.begin():
            row = await session.get(ModelRegistryORM, model_id)
            if row is None:
                return None
            _apply_record_fields(row, record, now)
            await session.flush()
            return _orm_to_record(row)

    async def update_health_status_if_eligible(
        self,
        model_id: str,
        new_status: HealthStatus,
    ) -> bool:
        """Conditionally update health_status only when row exists and is not disabled."""
        now = self._clock.now()
        async with self._session_factory() as session, session.begin():
            stmt = (
                update(ModelRegistryORM)
                .where(
                    ModelRegistryORM.model_id == model_id,
                    ModelRegistryORM.health_status != HealthStatus.DISABLED.value,
                )
                .values(health_status=new_status.value, updated_at=now)
            )
            result = await session.execute(stmt)
            if isinstance(result, CursorResult):
                return (result.rowcount or 0) > 0
            return False

    async def delete(self, model_id: str) -> bool:
        """Physically delete a model record; returns True if deleted, False if missing."""
        async with self._session_factory() as session, session.begin():
            row = await session.get(ModelRegistryORM, model_id)
            if row is None:
                return False
            await session.delete(row)
            await session.flush()
            return True

    async def list_paginated(
        self,
        *,
        limit: int,
        after_model_id: str | None = None,
        status: HealthStatus | None = None,
        provider: ProviderType | None = None,
        deployment_type: DeploymentType | None = None,
        compliance_level: ComplianceLevel | None = None,
    ) -> tuple[list[ModelRecord], bool]:
        """Return a cursor-paginated slice ordered by model_id ASC plus has_more flag."""
        async with self._session_factory() as session:
            stmt = select(ModelRegistryORM)
            if after_model_id is not None:
                stmt = stmt.where(ModelRegistryORM.model_id > after_model_id)
            if status is not None:
                stmt = stmt.where(ModelRegistryORM.health_status == status.value)
            if provider is not None:
                stmt = stmt.where(ModelRegistryORM.provider == provider.value)
            if deployment_type is not None:
                stmt = stmt.where(ModelRegistryORM.deployment_type == deployment_type.value)
            if compliance_level is not None:
                stmt = stmt.where(ModelRegistryORM.compliance_level == compliance_level.value)

            stmt = stmt.order_by(ModelRegistryORM.model_id.asc()).limit(limit + 1)
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > limit
            page = rows[:limit]
            return [_orm_to_record(row) for row in page], has_more
