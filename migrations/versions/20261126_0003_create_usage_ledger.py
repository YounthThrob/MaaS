"""create usage_ledger table for token metering and cost accounting (BIL-01, BIL-02)

Revision ID: 0003_create_usage_ledger
Revises: 0002_add_tenant_cost_center_virtual_key
Create Date: 2026-11-26 01:10:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_create_usage_ledger"
down_revision: str | None = "0002_add_tenant_cost_center_virtual_key"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "usage_ledger",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("cost_center_id", sa.String(length=64), nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("input_cost", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("output_cost", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("total_cost", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("currency", sa.String(length=8), nullable=False, server_default="CNY"),
        sa.Column("is_estimated", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_usage_ledger_trace_id", "usage_ledger", ["trace_id"], unique=False)
    op.create_index(
        "ix_usage_ledger_tenant_created",
        "usage_ledger",
        ["tenant_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_usage_ledger_cc_created",
        "usage_ledger",
        ["cost_center_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_usage_ledger_cc_created", table_name="usage_ledger")
    op.drop_index("ix_usage_ledger_tenant_created", table_name="usage_ledger")
    op.drop_index("ix_usage_ledger_trace_id", table_name="usage_ledger")
    op.drop_table("usage_ledger")
