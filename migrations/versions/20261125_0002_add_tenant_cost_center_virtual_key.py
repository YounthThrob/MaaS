"""add tenant, cost_center, and virtual_key tables

Revision ID: 0002_add_tenant_cost_center_virtual_key
Revises: 0001_create_model_registry
Create Date: 2026-11-25 15:28:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_add_tenant_cost_center_virtual_key"
down_revision: str | None = "0001_create_model_registry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column(
            "default_compliance_level",
            sa.String(length=32),
            nullable=False,
            server_default="L1_PUBLIC",
        ),
        sa.Column("safety_policy", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_tenants"),
    )
    op.create_index("ix_tenants_created_id", "tenants", ["created_at", "id"], unique=False)

    op.create_table(
        "cost_centers",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column(
            "monthly_budget",
            sa.Numeric(precision=18, scale=8, asdecimal=True),
            nullable=True,
        ),
        sa.Column(
            "current_spend",
            sa.Numeric(precision=18, scale=8, asdecimal=True),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "limit_action",
            sa.String(length=32),
            nullable=False,
            server_default="hard_limit",
        ),
        sa.Column("alert_thresholds", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_cost_centers_tenant_id"),
        sa.PrimaryKeyConstraint("id", name="pk_cost_centers"),
    )
    op.create_index(
        "ix_cost_centers_tenant_created_id",
        "cost_centers",
        ["tenant_id", "created_at", "id"],
        unique=False,
    )

    op.create_table(
        "virtual_keys",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("cost_center_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=True),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("key_prefix", sa.String(length=32), nullable=False),
        sa.Column("allowed_models", sa.JSON(), nullable=False),
        sa.Column("max_compliance_level", sa.String(length=32), nullable=False),
        sa.Column("rpm_limit", sa.Integer(), nullable=True),
        sa.Column("tpm_limit", sa.Integer(), nullable=True),
        sa.Column(
            "key_budget",
            sa.Numeric(precision=18, scale=8, asdecimal=True),
            nullable=True,
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], name="fk_virtual_keys_tenant_id"),
        sa.ForeignKeyConstraint(
            ["cost_center_id"],
            ["cost_centers.id"],
            name="fk_virtual_keys_cost_center_id",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_virtual_keys"),
    )
    op.create_index("uq_virtual_keys_key_hash", "virtual_keys", ["key_hash"], unique=True)
    op.create_index(
        "ix_virtual_keys_tenant_created_id",
        "virtual_keys",
        ["tenant_id", "created_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_virtual_keys_cost_center_id",
        "virtual_keys",
        ["cost_center_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_virtual_keys_cost_center_id", table_name="virtual_keys")
    op.drop_index("ix_virtual_keys_tenant_created_id", table_name="virtual_keys")
    op.drop_index("uq_virtual_keys_key_hash", table_name="virtual_keys")
    op.drop_table("virtual_keys")

    op.drop_index("ix_cost_centers_tenant_created_id", table_name="cost_centers")
    op.drop_table("cost_centers")

    op.drop_index("ix_tenants_created_id", table_name="tenants")
    op.drop_table("tenants")
