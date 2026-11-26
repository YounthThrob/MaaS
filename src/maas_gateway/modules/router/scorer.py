"""Pluggable CandidateScorer protocol and SLA/scene weighted scorer (RTR-03)."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from maas_gateway.modules.registry import ModelRecord
from maas_gateway.modules.router.latency import LatencyTracker
from maas_gateway.modules.router.schemas import (
    PolicyGroupConfig,
    RouteIntent,
    RouteScene,
    RouteSLA,
)


class SLAWeights(BaseModel):
    """Non-negative scoring weights for cost, latency, and quality dimensions."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    cost: float = Field(ge=0.0)
    latency: float = Field(ge=0.0)
    quality: float = Field(ge=0.0)

    @model_validator(mode="after")
    def _validate_positive_sum(self) -> "SLAWeights":
        if self.cost + self.latency + self.quality <= 0.0:
            raise ValueError("Sum of SLA weights (cost + latency + quality) must be > 0")
        return self


DEFAULT_SLA_WEIGHTS: dict[RouteSLA, SLAWeights] = {
    RouteSLA.LOW_COST: SLAWeights(cost=0.65, latency=0.20, quality=0.15),
    RouteSLA.LOW_LATENCY: SLAWeights(cost=0.15, latency=0.70, quality=0.15),
    RouteSLA.HIGH_QUALITY: SLAWeights(cost=0.10, latency=0.15, quality=0.75),
    RouteSLA.BALANCED: SLAWeights(cost=0.30, latency=0.35, quality=0.35),
}


class RoutingPolicyConfig(BaseModel):
    """Hot-reloadable routing policy containing SLA weights and virtual policy groups."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sla_weights: dict[RouteSLA, SLAWeights] = Field(
        default_factory=lambda: dict(DEFAULT_SLA_WEIGHTS)
    )
    policy_groups: dict[str, PolicyGroupConfig] = Field(default_factory=dict)


@dataclass(frozen=True)
class ScoredCandidate:
    """Candidate model paired with its computed composite routing score."""

    model: ModelRecord
    score: float


class CandidateScorer(Protocol):
    """Protocol for ranking hard-filtered candidate models."""

    def rank(
        self,
        candidates: Sequence[ModelRecord],
        *,
        intent: RouteIntent,
    ) -> list[ModelRecord]:
        """Return candidates ordered from highest to lowest priority."""
        ...


class DefaultCandidateScorer:
    """Deterministic baseline ordering: quality_tier DESC, baseline_ttft_ms ASC, model_id ASC."""

    def rank(
        self,
        candidates: Sequence[ModelRecord],
        *,
        intent: RouteIntent,
    ) -> list[ModelRecord]:
        del intent
        return sorted(
            candidates,
            key=lambda m: (-m.quality_tier, m.baseline_ttft_ms, m.model_id),
        )


def _reverse_min_max(value: float, low: float, high: float) -> float:
    """Normalize a lower-is-better metric into [0.0, 1.0] (1.0 when all values tie)."""
    if high <= low:
        return 1.0
    return max(0.0, min(1.0, (high - value) / (high - low)))


class WeightedCandidateScorer:
    """Multi-dimensional SLA & scene weighted scorer backed by live TTFT tracking (RTR-03)."""

    def __init__(
        self,
        *,
        latency_tracker: LatencyTracker | None = None,
        sla_weights: dict[RouteSLA, SLAWeights] | None = None,
    ) -> None:
        self._latency_tracker = latency_tracker or LatencyTracker()
        self._sla_weights: dict[RouteSLA, SLAWeights] = dict(DEFAULT_SLA_WEIGHTS)
        if sla_weights:
            self._sla_weights.update(sla_weights)

    def get_sla_weights(self) -> dict[RouteSLA, SLAWeights]:
        """Return a shallow copy of active SLA weights."""
        return dict(self._sla_weights)

    def update_sla_weights(self, sla_weights: dict[RouteSLA, SLAWeights]) -> None:
        """Atomically replace SLA weights while preserving defaults for unspecified tiers."""
        merged = dict(DEFAULT_SLA_WEIGHTS)
        merged.update(sla_weights)
        self._sla_weights = merged

    def rank_with_scores(
        self,
        candidates: Sequence[ModelRecord],
        *,
        intent: RouteIntent,
    ) -> list[ScoredCandidate]:
        """Score and sort candidates by SLA weights, live TTFT, price, and scene quality."""
        if not candidates:
            return []

        sla = intent.sla or RouteSLA.BALANCED
        weights = self._sla_weights.get(sla, DEFAULT_SLA_WEIGHTS[RouteSLA.BALANCED])
        weight_sum = weights.cost + weights.latency + weights.quality

        # Price floats are used strictly for relative ranking, never for billing calculations.
        unit_costs = [float(m.input_price_per_1m + m.output_price_per_1m) for m in candidates]
        ttfts = [
            live
            if (live := self._latency_tracker.get_ttft(m.model_id)) is not None
            else float(m.baseline_ttft_ms)
            for m in candidates
        ]
        min_cost, max_cost = min(unit_costs), max(unit_costs)
        min_ttft, max_ttft = min(ttfts), max(ttfts)

        scored: list[ScoredCandidate] = []
        for model, cost, ttft in zip(candidates, unit_costs, ttfts, strict=True):
            cost_score = _reverse_min_max(cost, min_cost, max_cost)
            latency_score = _reverse_min_max(ttft, min_ttft, max_ttft)
            scene_bonus = (
                0.05 if intent.scene is RouteScene.CODING and model.capabilities.reasoning else 0.0
            )
            quality_score = min(1.0, (model.quality_tier / 5.0) + scene_bonus)
            composite = (
                weights.cost * cost_score
                + weights.latency * latency_score
                + weights.quality * quality_score
            ) / weight_sum
            scored.append(ScoredCandidate(model=model, score=round(composite, 4)))

        scored.sort(key=lambda item: (-item.score, item.model.model_id))
        return scored

    def rank(
        self,
        candidates: Sequence[ModelRecord],
        *,
        intent: RouteIntent,
    ) -> list[ModelRecord]:
        """Return candidates ordered by descending composite score and model_id tie-breaker."""
        return [item.model for item in self.rank_with_scores(candidates, intent=intent)]
