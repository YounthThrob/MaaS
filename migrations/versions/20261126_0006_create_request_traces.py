"""create request_traces table for request-level latency and routing observability (OBS-02, OBS-03)

Revision ID: 0006_create_request_traces
Revises: 0005_create_budget_alerts
Create Date: 2026-11-26 02:42:00+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_create_request_traces"
down_revision: str | None = "0005_create_budget_alerts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "request_traces",
        sa.Column("trace_id", sa.String(length=64), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=False),
        sa.Column("key_id", sa.String(length=64), nullable=False),
        sa.Column("requested_model", sa.String(length=128), nullable=False),
        sa.Column("selected_model", sa.String(length=128), nullable=True),
        sa.Column("route_reason", sa.JSON(), nullable=True),
        sa.Column("fallback_used", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("fallback_attempts", sa.JSON(), nullable=False),
        sa.Column("safety_events", sa.JSON(), nullable=False),
        sa.Column("gateway_overhead_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("ttft_ms", sa.Float(), nullable=True),
        sa.Column("tpot_ms", sa.Float(), nullable=True),
        sa.Column("total_latency_ms", sa.Float(), nullable=False, server_default="0"),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status_code", sa.Integer(), nullable=False, server_default="200"),
        sa.Column("error_type", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("trace_id"),
    )
    op.create_index(
        "ix_request_traces_tenant_created",
        "request_traces",
        ["tenant_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_request_traces_model_created",
        "request_traces",
        ["selected_model", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_request_traces_model_created", table_name="request_traces")
    op.drop_index("ix_request_traces_tenant_created", table_name="request_traces")
    op.drop_table("request_traces")
