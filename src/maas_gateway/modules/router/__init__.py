"""Model Router module public exports (model-router)."""

from maas_gateway.modules.router.latency import LatencyTracker
from maas_gateway.modules.router.schemas import (
    FallbackAttempt,
    PolicyGroupConfig,
    RouteDecision,
    RouteIntent,
    RouteReason,
    RouteScene,
    RouteSLA,
    parse_route_intent,
)
from maas_gateway.modules.router.scorer import (
    DEFAULT_SLA_WEIGHTS,
    CandidateScorer,
    DefaultCandidateScorer,
    RoutingPolicyConfig,
    ScoredCandidate,
    SLAWeights,
    WeightedCandidateScorer,
)
from maas_gateway.modules.router.service import AUTO_MODEL_NAME, RouterService

__all__ = [
    "AUTO_MODEL_NAME",
    "DEFAULT_SLA_WEIGHTS",
    "CandidateScorer",
    "DefaultCandidateScorer",
    "FallbackAttempt",
    "LatencyTracker",
    "PolicyGroupConfig",
    "RouteDecision",
    "RouteIntent",
    "RouteReason",
    "RouteSLA",
    "RouteScene",
    "RouterService",
    "RoutingPolicyConfig",
    "SLAWeights",
    "ScoredCandidate",
    "WeightedCandidateScorer",
    "parse_route_intent",
]
