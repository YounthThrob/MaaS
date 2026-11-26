"""Pluggable CandidateScorer protocol and deterministic baseline scorer (RTR-03)."""

from collections.abc import Sequence
from typing import Protocol

from maas_gateway.modules.registry import ModelRecord
from maas_gateway.modules.router.schemas import RouteIntent


class CandidateScorer(Protocol):
    """Protocol for ranking hard-filtered candidate models (extended in 2.2)."""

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
        del intent  # Baseline scorer ignores SLA weights; WeightedCandidateScorer handles SLA (2.2)
        return sorted(
            candidates,
            key=lambda m: (-m.quality_tier, m.baseline_ttft_ms, m.model_id),
        )
