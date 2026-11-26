"""add budget_action column to virtual_keys (BIL-03, GW-05)

Revision ID: 0004_add_virtual_key_budget_action
Revises: 0003_create_usage_ledger
Create Date: 2026-11-26 01:17:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_add_virtual_key_budget_action"
down_revision: str | None = "0003_create_usage_ledger"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("virtual_keys") as batch_op:
        batch_op.add_column(
            sa.Column(
                "budget_action",
                sa.String(length=32),
                nullable=False,
                server_default="hard_limit",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("virtual_keys") as batch_op:
        batch_op.drop_column("budget_action")
