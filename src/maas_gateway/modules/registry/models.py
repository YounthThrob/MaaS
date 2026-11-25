"""SQLAlchemy 2.0 ORM model for the model_registry table."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, DateTime, Index, Integer, Numeric, String, TypeDecorator
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column

from maas_gateway.core.db import Base


class DecimalNumeric(TypeDecorator[Decimal]):
    """Cross-database Numeric(18, 8) preserving exact Decimal precision on SQLite & PostgreSQL."""

    impl = Numeric(18, 8, asdecimal=True)
    cache_ok = True

    def process_bind_param(self, value: Decimal | None, dialect: Dialect) -> Any:  # Any: driver val
        if value is None:
            return None
        if dialect.name == "sqlite":
            return format(value, "f")
        return value

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:  # Any: raw val
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))


class ModelRegistryORM(Base):
    """Persistent model registry record (REG-01~04)."""

    __tablename__ = "model_registry"
    __table_args__ = (
        Index("ix_model_registry_health_status", "health_status"),
        Index("ix_model_registry_compliance_level", "compliance_level"),
        Index("ix_model_registry_provider", "provider"),
    )

    model_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    upstream_model: Mapped[str] = mapped_column(String(256), nullable=False)
    api_base: Mapped[str] = mapped_column(String(512), nullable=False)
    api_key_ref: Mapped[str | None] = mapped_column(String(128), nullable=True)
    context_window: Mapped[int] = mapped_column(Integer, nullable=False)
    max_output_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    capabilities: Mapped[dict[str, bool]] = mapped_column(JSON, nullable=False)
    quality_tier: Mapped[int] = mapped_column(Integer, nullable=False)
    baseline_ttft_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    input_price_per_1m: Mapped[Decimal] = mapped_column(
        DecimalNumeric(),
        nullable=False,
        default=Decimal("0"),
    )
    output_price_per_1m: Mapped[Decimal] = mapped_column(
        DecimalNumeric(),
        nullable=False,
        default=Decimal("0"),
    )
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="CNY")
    deployment_region: Mapped[str] = mapped_column(String(64), nullable=False)
    deployment_type: Mapped[str] = mapped_column(String(32), nullable=False)
    compliance_level: Mapped[str] = mapped_column(String(32), nullable=False)
    health_status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
