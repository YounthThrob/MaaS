"""create budget_alerts table with per-period threshold deduplication (BIL-03)

Revision ID: 0005_create_budget_alerts
Revises: 0004_add_virtual_key_budget_action
Create Date: 2026-11-26 01:36:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_create_budget_alerts"
down_revision: str | None = "0004_add_virtual_key_budget_action"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "budget_alerts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("cost_center_id", sa.String(length=64), nullable=False),
        sa.Column("billing_period", sa.String(length=16), nullable=False),
        sa.Column("threshold_pct", sa.Integer(), nullable=False),
        sa.Column("spend_snapshot", sa.Numeric(precision=18, scale=8), nullable=False),
        sa.Column("delivery_status", sa.String(length=16), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "cost_center_id",
            "billing_period",
            "threshold_pct",
            name="uq_budget_alert_period_threshold",
        ),
    )
    op.create_index(
        "ix_budget_alerts_cc_period",
        "budget_alerts",
        ["cost_center_id", "billing_period"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_budget_alerts_cc_period", table_name="budget_alerts")
    op.drop_table("budget_alerts")
