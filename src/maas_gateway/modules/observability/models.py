"""SQLAlchemy 2.0 ORM model for request_traces (OBS-02, OBS-03)."""

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from maas_gateway.core.db import Base


class RequestTraceORM(Base):
    """Persistent request-level trace metadata (never stores raw prompt/completion plaintext)."""

    __tablename__ = "request_traces"
    __table_args__ = (
        Index("ix_request_traces_tenant_created", "tenant_id", "created_at"),
        Index("ix_request_traces_model_created", "selected_model", "created_at"),
    )

    trace_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False)
    key_id: Mapped[str] = mapped_column(String(64), nullable=False)
    requested_model: Mapped[str] = mapped_column(String(128), nullable=False)
    selected_model: Mapped[str | None] = mapped_column(String(128), nullable=True)
    route_reason: Mapped[dict[str, Any] | None] = mapped_column(  # Any: structured JSON
        JSON,
        nullable=True,
    )
    fallback_used: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    fallback_attempts: Mapped[list[dict[str, Any]]] = mapped_column(  # Any: JSON attempt list
        JSON,
        nullable=False,
        default=list,
    )
    safety_events: Mapped[list[dict[str, Any]]] = mapped_column(  # Any: JSON safety events
        JSON,
        nullable=False,
        default=list,
    )
    gateway_overhead_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    ttft_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    tpot_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    total_latency_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    prompt_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False, default=200)
    error_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
