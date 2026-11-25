"""Control-plane endpoints for tenant management (/admin/v1/tenants)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from maas_gateway.api.deps import get_gateway_service
from maas_gateway.modules.gateway import (
    GatewayService,
    TenantCreateRequest,
    TenantListResponse,
    TenantResponse,
)

router = APIRouter(prefix="/tenants", tags=["admin-tenants"])


@router.post("", response_model=TenantResponse, status_code=status.HTTP_201_CREATED)
async def create_tenant(
    payload: TenantCreateRequest,
    gateway: Annotated[GatewayService, Depends(get_gateway_service)],
) -> TenantResponse:
    """Create a new tenant."""
    return await gateway.create_tenant(payload)


@router.get("", response_model=TenantListResponse)
async def list_tenants(
    gateway: Annotated[GatewayService, Depends(get_gateway_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query()] = None,
) -> TenantListResponse:
    """List tenants with cursor pagination."""
    return await gateway.list_tenants(limit=limit, cursor=cursor)
