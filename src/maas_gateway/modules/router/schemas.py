"""Routing intent, policy group, and decision DTOs for Model Router (RTR-01~04)."""

import json
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from maas_gateway.core.errors import InvalidRouteHeaderError
from maas_gateway.modules.registry import ComplianceLevel, ModelRecord


class RouteScene(str, Enum):
    """Supported X-Maas-Scene values (RTR-02)."""

    CHAT = "chat"
    CODING = "coding"
    RAG = "rag"
    SUMMARIZATION = "summarization"
    EXTRACTION = "extraction"


class RouteSLA(str, Enum):
    """Supported X-Maas-SLA optimization tiers (RTR-02)."""

    LOW_LATENCY = "low_latency"
    BALANCED = "balanced"
    HIGH_QUALITY = "high_quality"
    LOW_COST = "low_cost"


class RouteIntent(BaseModel):
    """Parsed and validated per-request routing intent headers (RTR-02)."""

    model_config = ConfigDict(frozen=True)

    scene: RouteScene | None = None
    sla: RouteSLA | None = None
    compliance: ComplianceLevel = ComplianceLevel.L1_PUBLIC


class PolicyGroupConfig(BaseModel):
    """Named virtual routing policy group configuration (RTR-01)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    scene: RouteScene | None = None
    sla: RouteSLA | None = None
    compliance: ComplianceLevel | None = None
    allowed_models: list[str] | None = None


class RouteReason(BaseModel):
    """Structured routing decision summary serialized into X-Maas-Route-Reason (RTR-04)."""

    model_config = ConfigDict(frozen=True)

    strategy: str
    selected: str
    compliance: str
    scene: str | None = None
    sla: str | None = None
    candidates: int = Field(default=1, ge=1)
    filtered_out: dict[str, int] = Field(default_factory=dict)
    fallback_chain: list[str] = Field(default_factory=list)
    score: float | None = None

    def to_header_json(self) -> str:
        """Serialize route reason into compact JSON for X-Maas-Route-Reason header."""
        payload: dict[str, Any] = {
            "strategy": self.strategy,
            "selected": self.selected,
            "compliance": self.compliance,
            "candidates": self.candidates,
            "fallback_chain": self.fallback_chain,
        }
        if self.scene is not None:
            payload["scene"] = self.scene
        if self.sla is not None:
            payload["sla"] = self.sla
        if self.filtered_out:
            payload["filtered_out"] = self.filtered_out
        if self.score is not None:
            payload["score"] = self.score
        return json.dumps(payload, separators=(",", ":"))


class FallbackAttempt(BaseModel):
    """Record of a failed upstream candidate attempt during automatic fallback (RTR-03)."""

    model_config = ConfigDict(frozen=True)

    model_id: str
    error_code: str
    status_code: int | None = None
    latency_ms: int = Field(default=0, ge=0)


class RouteDecision(BaseModel):
    """Final routing output containing selected model, ordered candidates, and route reason."""

    model_config = ConfigDict(frozen=True)

    selected_model: ModelRecord
    candidates: tuple[ModelRecord, ...]
    reason: RouteReason
    effective_scene: str | None = None
    effective_sla: RouteSLA | None = None
    effective_compliance: ComplianceLevel = ComplianceLevel.L1_PUBLIC


def parse_route_intent(
    *,
    scene: str | None = None,
    sla: str | None = None,
    compliance: str | None = None,
) -> RouteIntent:
    """Validate X-Maas-Scene, X-Maas-SLA, and X-Maas-Compliance headers (RTR-02)."""
    parsed_scene: RouteScene | None = None
    if scene is not None and scene.strip():
        raw_scene = scene.strip().lower()
        try:
            parsed_scene = RouteScene(raw_scene)
        except ValueError as exc:
            allowed = ", ".join(item.value for item in RouteScene)
            raise InvalidRouteHeaderError(
                f"Invalid X-Maas-Scene '{scene}'. Expected one of: {allowed}",
                param="X-Maas-Scene",
            ) from exc

    parsed_sla: RouteSLA | None = None
    if sla is not None and sla.strip():
        raw_sla = sla.strip().lower()
        try:
            parsed_sla = RouteSLA(raw_sla)
        except ValueError as exc:
            allowed = ", ".join(item.value for item in RouteSLA)
            raise InvalidRouteHeaderError(
                f"Invalid X-Maas-SLA '{sla}'. Expected one of: {allowed}",
                param="X-Maas-SLA",
            ) from exc

    parsed_compliance = ComplianceLevel.L1_PUBLIC
    if compliance is not None and compliance.strip():
        raw_compliance = compliance.strip()
        try:
            parsed_compliance = ComplianceLevel(raw_compliance)
        except ValueError as exc:
            allowed = ", ".join(item.value for item in ComplianceLevel)
            raise InvalidRouteHeaderError(
                f"Invalid X-Maas-Compliance '{compliance}'. Expected one of: {allowed}",
                param="X-Maas-Compliance",
            ) from exc

    return RouteIntent(
        scene=parsed_scene,
        sla=parsed_sla,
        compliance=parsed_compliance,
    )
