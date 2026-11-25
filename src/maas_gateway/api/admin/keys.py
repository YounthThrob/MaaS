"""Control-plane endpoints for virtual key issuance, listing, and revocation (/admin/v1/keys)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, status

from maas_gateway.api.deps import get_gateway_service
from maas_gateway.modules.gateway import (
    GatewayService,
    VirtualKeyCreateRequest,
    VirtualKeyIssuedResponse,
    VirtualKeyListResponse,
    VirtualKeyResponse,
)

router = APIRouter(prefix="/keys", tags=["admin-keys"])


@router.post("", response_model=VirtualKeyIssuedResponse, status_code=status.HTTP_201_CREATED)
async def issue_virtual_key(
    payload: VirtualKeyCreateRequest,
    gateway: Annotated[GatewayService, Depends(get_gateway_service)],
) -> VirtualKeyIssuedResponse:
    """Issue a new virtual key and return plaintext api_key once."""
    return await gateway.issue_virtual_key(payload)


@router.get("", response_model=VirtualKeyListResponse)
async def list_virtual_keys(
    gateway: Annotated[GatewayService, Depends(get_gateway_service)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    tenant_id: Annotated[str | None, Query()] = None,
    cost_center_id: Annotated[str | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
) -> VirtualKeyListResponse:
    """List masked virtual keys with optional tenant/cost-center filters and cursor pagination."""
    return await gateway.list_virtual_keys(
        limit=limit,
        tenant_id=tenant_id,
        cost_center_id=cost_center_id,
        cursor=cursor,
    )


@router.post("/{key_id}/revoke", response_model=VirtualKeyResponse)
async def revoke_virtual_key(
    key_id: str,
    gateway: Annotated[GatewayService, Depends(get_gateway_service)],
) -> VirtualKeyResponse:
    """Idempotently revoke a virtual key."""
    return await gateway.revoke_virtual_key(key_id)
