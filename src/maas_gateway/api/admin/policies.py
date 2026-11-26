"""Control-plane routing policy endpoints (/admin/v1/policies/routing, PRD §5.2)."""

from typing import Annotated

from fastapi import APIRouter, Depends

from maas_gateway.api.deps import get_router_service
from maas_gateway.modules.router import RouterService, RoutingPolicyConfig

router = APIRouter(prefix="/policies", tags=["admin-policies"])


@router.get("/routing", response_model=RoutingPolicyConfig)
async def get_routing_policy(
    router_service: Annotated[RouterService, Depends(get_router_service)],
) -> RoutingPolicyConfig:
    """Return the active SLA scoring weights and virtual routing policy groups."""
    return router_service.get_routing_policy()


@router.put("/routing", response_model=RoutingPolicyConfig)
async def update_routing_policy(
    payload: RoutingPolicyConfig,
    router_service: Annotated[RouterService, Depends(get_router_service)],
) -> RoutingPolicyConfig:
    """Hot-reload SLA scoring weights and virtual routing policy groups."""
    return router_service.update_routing_policy(payload)
