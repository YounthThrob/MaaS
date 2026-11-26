"""SQLAlchemy 2.0 ORM models for Billing & Metering (usage_ledger, BIL-01~02)."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Index, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from maas_gateway.core.db import Base


class UsageLedgerORM(Base):
    """Persistent token usage and Decimal cost ledger per completed request."""

    __tablename__ = "usage_ledger"
    __table_args__ = (
        Index("ix_usage_ledger_trace_id", "trace_id"),
        Index("ix_usage_ledger_tenant_created", "tenant_id", "created_at"),
        Index("ix_usage_ledger_cc_created", "cost_center_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    cost_center_id: Mapped[str] = mapped_column(String(64), nullable=False)
    key_id: Mapped[str] = mapped_column(String(64), nullable=False)
    model_id: Mapped[str] = mapped_column(String(128), nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    input_cost: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    output_cost: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    total_cost: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    is_estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
