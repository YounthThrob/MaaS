"""Control-plane endpoints for cost center management (/admin/v1/cost-centers)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from maas_gateway.api.deps import get_gateway_service
from maas_gateway.modules.gateway import (
    CostCenterCreateRequest,
    CostCenterListResponse,
    CostCenterResponse,
    GatewayService,
)

router = APIRouter(prefix="/cost-centers", tags=["admin-cost-centers"])


@router.post("", response_model=CostCenterResponse, status_code=status.HTTP_201_CREATED)
async def create_cost_center(
    payload: CostCenterCreateRequest,
    gateway: Annotated[GatewayService, Depends(get_gateway_service)],
) -> CostCenterResponse:
    """Create a cost center under an existing tenant."""
    return await gateway.create_cost_center(payload)


@router.get("", response_model=CostCenterListResponse)
async def list_cost_centers(
    gateway: Annotated[GatewayService, Depends(get_gateway_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    tenant_id: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
) -> CostCenterListResponse:
    """List cost centers with optional tenant_id isolation and cursor pagination."""
    return await gateway.list_cost_centers(limit=limit, tenant_id=tenant_id, cursor=cursor)
