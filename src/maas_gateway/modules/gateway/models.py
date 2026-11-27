"""SQLAlchemy 2.0 ORM models for tenants, cost_centers, and virtual_keys (GW-01~03)."""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from maas_gateway.core.db import Base, DecimalNumeric


class TenantORM(Base):
    """Tenant organization record (GW-01)."""

    __tablename__ = "tenants"
    __table_args__ = (Index("ix_tenants_created_id", "created_at", "id"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    default_compliance_level: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="L1_PUBLIC",
    )
    safety_policy: Mapped[dict[str, Any]] = mapped_column(  # Any: extensible JSON policy
        JSON,
        nullable=False,
        default=dict,
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class CostCenterORM(Base):
    """Cost center scoped to a tenant (GW-01)."""

    __tablename__ = "cost_centers"
    __table_args__ = (Index("ix_cost_centers_tenant_created_id", "tenant_id", "created_at", "id"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("tenants.id"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    monthly_budget: Mapped[Decimal | None] = mapped_column(DecimalNumeric(), nullable=True)
    current_spend: Mapped[Decimal] = mapped_column(
        DecimalNumeric(),
        nullable=False,
        default=Decimal("0"),
    )
    limit_action: Mapped[str] = mapped_column(String(32), nullable=False, default="hard_limit")
    alert_thresholds: Mapped[list[int]] = mapped_column(
        JSON,
        nullable=False,
        default=lambda: [80, 95],
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VirtualKeyORM(Base):
    """Virtual API key with salted hash and fine-grained permissions (GW-02, GW-03)."""

    __tablename__ = "virtual_keys"
    __table_args__ = (
        Index("uq_virtual_keys_key_hash", "key_hash", unique=True),
        Index("ix_virtual_keys_tenant_created_id", "tenant_id", "created_at", "id"),
        Index("ix_virtual_keys_cost_center_id", "cost_center_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("tenants.id"),
        nullable=False,
    )
    cost_center_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("cost_centers.id"),
        nullable=False,
    )
    name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    key_prefix: Mapped[str] = mapped_column(String(32), nullable=False)
    allowed_models: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    max_compliance_level: Mapped[str] = mapped_column(String(32), nullable=False)
    rpm_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tpm_limit: Mapped[int | None] = mapped_column(Integer, nullable=True)
    key_budget: Mapped[Decimal | None] = mapped_column(DecimalNumeric(), nullable=True)
    budget_action: Mapped[str] = mapped_column(String(32), nullable=False, default="hard_limit")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AdminUserORM(Base):
    """Control-plane human administrator account (GW-02)."""

    __tablename__ = "admin_users"
    __table_args__ = (Index("uq_admin_users_username", "username", unique=True),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="super_admin")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AdminSessionORM(Base):
    """Revocable short-lived control-plane session storing only salted token hash (GW-02)."""

    __tablename__ = "admin_sessions"
    __table_args__ = (
        Index("uq_admin_sessions_token_hash", "token_hash", unique=True),
        Index("ix_admin_sessions_user_id", "admin_user_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    admin_user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
