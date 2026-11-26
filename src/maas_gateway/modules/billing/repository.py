"""Async repository for usage_ledger persistence (internal to billing module)."""

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.modules.billing.models import BudgetAlertORM, UsageLedgerORM
from maas_gateway.modules.billing.schemas import (
    COST_QUANT,
    BillingFilterQuery,
    BillingLedgerQuery,
    BillingSummaryItem,
    BillingSummaryQuery,
    BudgetAlertEntry,
    UsageLedgerEntry,
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _to_decimal(val: Decimal | float | int | str) -> Decimal:
    return Decimal(str(val)).quantize(COST_QUANT)


def _orm_to_entry(row: UsageLedgerORM) -> UsageLedgerEntry:
    return UsageLedgerEntry(
        id=row.id,
        trace_id=row.trace_id,
        tenant_id=row.tenant_id,
        cost_center_id=row.cost_center_id,
        key_id=row.key_id,
        model_id=row.model_id,
        prompt_tokens=row.prompt_tokens,
        completion_tokens=row.completion_tokens,
        total_tokens=row.total_tokens,
        input_cost=_to_decimal(row.input_cost),
        output_cost=_to_decimal(row.output_cost),
        total_cost=_to_decimal(row.total_cost),
        currency=row.currency,
        is_estimated=bool(row.is_estimated),
        created_at=_ensure_utc(row.created_at),
    )


class BillingRepository:
    """Data access layer for usage_ledger."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def insert_ledger(self, entry: UsageLedgerEntry) -> UsageLedgerEntry:
        """Persist a single usage_ledger entry."""
        async with self._session_factory() as session, session.begin():
            row = UsageLedgerORM(
                id=entry.id,
                trace_id=entry.trace_id,
                tenant_id=entry.tenant_id,
                cost_center_id=entry.cost_center_id,
                key_id=entry.key_id,
                model_id=entry.model_id,
                prompt_tokens=entry.prompt_tokens,
                completion_tokens=entry.completion_tokens,
                total_tokens=entry.total_tokens,
                input_cost=entry.input_cost,
                output_cost=entry.output_cost,
                total_cost=entry.total_cost,
                currency=entry.currency,
                is_estimated=entry.is_estimated,
                created_at=entry.created_at,
            )
            session.add(row)
            await session.flush()
            return _orm_to_entry(row)

    async def list_by_tenant(self, tenant_id: str) -> list[UsageLedgerEntry]:
        """List all ledger entries belonging to a specific tenant (tenant_id enforced)."""
        async with self._session_factory() as session:
            stmt = (
                select(UsageLedgerORM)
                .where(UsageLedgerORM.tenant_id == tenant_id)
                .order_by(UsageLedgerORM.created_at.asc(), UsageLedgerORM.id.asc())
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [_orm_to_entry(row) for row in rows]

    async def sum_spend_for_cost_center(
        self,
        cost_center_id: str,
        *,
        start: datetime,
        end: datetime,
    ) -> Decimal:
        """Return cumulative Decimal total_cost for a cost center within [start, end)."""
        async with self._session_factory() as session:
            stmt = select(func.coalesce(func.sum(UsageLedgerORM.total_cost), 0)).where(
                UsageLedgerORM.cost_center_id == cost_center_id,
                UsageLedgerORM.created_at >= start,
                UsageLedgerORM.created_at < end,
            )
            raw = (await session.execute(stmt)).scalar_one()
            return _to_decimal(raw)

    async def sum_spend_for_key(
        self,
        key_id: str,
        *,
        start: datetime,
        end: datetime,
    ) -> Decimal:
        """Return cumulative Decimal total_cost for a virtual key within [start, end)."""
        async with self._session_factory() as session:
            stmt = select(func.coalesce(func.sum(UsageLedgerORM.total_cost), 0)).where(
                UsageLedgerORM.key_id == key_id,
                UsageLedgerORM.created_at >= start,
                UsageLedgerORM.created_at < end,
            )
            raw = (await session.execute(stmt)).scalar_one()
            return _to_decimal(raw)

    async def try_insert_alert(self, entry: BudgetAlertEntry) -> bool:
        """Atomically insert a deduplicated alert record; returns False on unique conflict."""
        try:
            async with self._session_factory() as session, session.begin():
                row = BudgetAlertORM(
                    id=entry.id,
                    cost_center_id=entry.cost_center_id,
                    billing_period=entry.billing_period,
                    threshold_pct=entry.threshold_pct,
                    spend_snapshot=entry.spend_snapshot,
                    delivery_status=entry.delivery_status,
                    sent_at=entry.sent_at,
                )
                session.add(row)
                await session.flush()
            return True
        except IntegrityError:
            return False

    async def update_alert_status(self, alert_id: str, delivery_status: str) -> None:
        """Update delivery_status for a persisted budget alert."""
        async with self._session_factory() as session, session.begin():
            stmt = (
                update(BudgetAlertORM)
                .where(BudgetAlertORM.id == alert_id)
                .values(delivery_status=delivery_status)
            )
            await session.execute(stmt)

    async def list_alerts_for_cost_center(self, cost_center_id: str) -> list[BudgetAlertEntry]:
        """List persisted budget alert records for a cost center ordered by threshold."""
        async with self._session_factory() as session:
            stmt = (
                select(BudgetAlertORM)
                .where(BudgetAlertORM.cost_center_id == cost_center_id)
                .order_by(BudgetAlertORM.billing_period.asc(), BudgetAlertORM.threshold_pct.asc())
            )
            rows = (await session.execute(stmt)).scalars().all()
            return [
                BudgetAlertEntry(
                    id=row.id,
                    cost_center_id=row.cost_center_id,
                    billing_period=row.billing_period,
                    threshold_pct=row.threshold_pct,
                    spend_snapshot=_to_decimal(row.spend_snapshot),
                    delivery_status=row.delivery_status,
                    sent_at=_ensure_utc(row.sent_at),
                )
                for row in rows
            ]

    @staticmethod
    def _apply_filters(stmt: Any, query: BillingFilterQuery) -> Any:  # Any: SQLAlchemy Select
        if query.start_time is not None:
            stmt = stmt.where(UsageLedgerORM.created_at >= _ensure_utc(query.start_time))
        if query.end_time is not None:
            stmt = stmt.where(UsageLedgerORM.created_at <= _ensure_utc(query.end_time))
        if query.tenant_id is not None:
            stmt = stmt.where(UsageLedgerORM.tenant_id == query.tenant_id)
        if query.cost_center_id is not None:
            stmt = stmt.where(UsageLedgerORM.cost_center_id == query.cost_center_id)
        if query.model_id is not None:
            stmt = stmt.where(UsageLedgerORM.model_id == query.model_id)
        return stmt

    async def aggregate_summary(self, query: BillingSummaryQuery) -> list[BillingSummaryItem]:
        """Aggregate token usage and exact Decimal costs grouped by tenant/cost_center/model."""
        group_col = {
            "tenant": UsageLedgerORM.tenant_id,
            "cost_center": UsageLedgerORM.cost_center_id,
            "model": UsageLedgerORM.model_id,
        }[query.group_by]

        async with self._session_factory() as session:
            stmt = select(
                group_col.label("group_key"),
                UsageLedgerORM.currency.label("currency"),
                func.count(UsageLedgerORM.id).label("request_count"),
                func.coalesce(func.sum(UsageLedgerORM.prompt_tokens), 0).label("prompt_tokens"),
                func.coalesce(func.sum(UsageLedgerORM.completion_tokens), 0).label(
                    "completion_tokens"
                ),
                func.coalesce(func.sum(UsageLedgerORM.total_tokens), 0).label("total_tokens"),
                func.coalesce(func.sum(UsageLedgerORM.total_cost), 0).label("total_cost"),
            )
            stmt = self._apply_filters(stmt, query)
            stmt = stmt.group_by(group_col, UsageLedgerORM.currency).order_by(
                group_col.asc(),
                UsageLedgerORM.currency.asc(),
            )
            rows = (await session.execute(stmt)).all()
            return [
                BillingSummaryItem(
                    group_key=str(row.group_key),
                    currency=str(row.currency),
                    request_count=int(row.request_count),
                    prompt_tokens=int(row.prompt_tokens),
                    completion_tokens=int(row.completion_tokens),
                    total_tokens=int(row.total_tokens),
                    total_cost=_to_decimal(row.total_cost),
                )
                for row in rows
            ]

    async def list_ledger_paginated(
        self,
        query: BillingLedgerQuery,
        *,
        cursor: tuple[datetime, str] | None = None,
    ) -> tuple[list[UsageLedgerEntry], bool]:
        """Return cursor-paginated usage_ledger entries ordered by created_at DESC, id DESC."""
        async with self._session_factory() as session:
            stmt = self._apply_filters(select(UsageLedgerORM), query)
            if cursor is not None:
                c_dt, c_id = cursor
                stmt = stmt.where(
                    or_(
                        UsageLedgerORM.created_at < c_dt,
                        and_(UsageLedgerORM.created_at == c_dt, UsageLedgerORM.id < c_id),
                    )
                )
            stmt = stmt.order_by(
                UsageLedgerORM.created_at.desc(),
                UsageLedgerORM.id.desc(),
            ).limit(query.limit + 1)
            rows = list((await session.execute(stmt)).scalars().all())
            has_more = len(rows) > query.limit
            return [_orm_to_entry(r) for r in rows[: query.limit]], has_more

    async def list_ledger_for_export(self, query: BillingFilterQuery) -> list[UsageLedgerEntry]:
        """Return filtered usage_ledger entries ordered chronologically for billing export."""
        async with self._session_factory() as session:
            stmt = self._apply_filters(select(UsageLedgerORM), query)
            stmt = stmt.order_by(UsageLedgerORM.created_at.asc(), UsageLedgerORM.id.asc())
            rows = (await session.execute(stmt)).scalars().all()
            return [_orm_to_entry(row) for row in rows]
