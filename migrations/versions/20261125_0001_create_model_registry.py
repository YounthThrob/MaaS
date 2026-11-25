"""create model_registry table

Revision ID: 0001_create_model_registry
Revises:
Create Date: 2026-11-25 14:58:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_create_model_registry"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_registry",
        sa.Column("model_id", sa.String(length=128), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("upstream_model", sa.String(length=256), nullable=False),
        sa.Column("api_base", sa.String(length=512), nullable=False),
        sa.Column("api_key_ref", sa.String(length=128), nullable=True),
        sa.Column("context_window", sa.Integer(), nullable=False),
        sa.Column("max_output_tokens", sa.Integer(), nullable=False),
        sa.Column("capabilities", sa.JSON(), nullable=False),
        sa.Column("quality_tier", sa.Integer(), nullable=False),
        sa.Column("baseline_ttft_ms", sa.Integer(), nullable=False),
        sa.Column(
            "input_price_per_1m",
            sa.Numeric(precision=18, scale=8, asdecimal=True),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "output_price_per_1m",
            sa.Numeric(precision=18, scale=8, asdecimal=True),
            nullable=False,
            server_default="0",
        ),
        sa.Column("currency", sa.String(length=8), nullable=False, server_default="CNY"),
        sa.Column("deployment_region", sa.String(length=64), nullable=False),
        sa.Column("deployment_type", sa.String(length=32), nullable=False),
        sa.Column("compliance_level", sa.String(length=32), nullable=False),
        sa.Column("health_status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("model_id", name="pk_model_registry"),
    )
    op.create_index(
        "ix_model_registry_health_status",
        "model_registry",
        ["health_status"],
        unique=False,
    )
    op.create_index(
        "ix_model_registry_compliance_level",
        "model_registry",
        ["compliance_level"],
        unique=False,
    )
    op.create_index(
        "ix_model_registry_provider",
        "model_registry",
        ["provider"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_model_registry_provider", table_name="model_registry")
    op.drop_index("ix_model_registry_compliance_level", table_name="model_registry")
    op.drop_index("ix_model_registry_health_status", table_name="model_registry")
    op.drop_table("model_registry")
