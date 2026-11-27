"""Control-plane administrator authentication endpoints (/admin/v1/auth/*)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status

from maas_gateway.api.deps import get_admin_auth_service, require_admin
from maas_gateway.modules.gateway import (
    AdminAuthService,
    AdminChangePasswordRequest,
    AdminLoginRequest,
    AdminLoginResponse,
    AdminPrincipal,
    AdminUserResponse,
)

router = APIRouter(prefix="/auth", tags=["admin-auth"])


def _extract_client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip() or None
    return request.client.host if request.client else None


@router.post("/login", response_model=AdminLoginResponse)
async def admin_login(
    payload: AdminLoginRequest,
    request: Request,
    auth_service: Annotated[AdminAuthService, Depends(get_admin_auth_service)],
) -> AdminLoginResponse:
    """Authenticate an administrator and issue a short-lived adm-maas-* session token."""
    return await auth_service.login(
        payload,
        client_ip=_extract_client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def admin_logout(
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
    auth_service: Annotated[AdminAuthService, Depends(get_admin_auth_service)],
) -> Response:
    """Revoke the current administrator session token."""
    await auth_service.logout(principal)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=AdminUserResponse)
async def admin_me(
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
    auth_service: Annotated[AdminAuthService, Depends(get_admin_auth_service)],
) -> AdminUserResponse:
    """Return the authenticated administrator's sanitized profile."""
    return await auth_service.get_profile(principal)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
async def admin_change_password(
    payload: AdminChangePasswordRequest,
    principal: Annotated[AdminPrincipal, Depends(require_admin)],
    auth_service: Annotated[AdminAuthService, Depends(get_admin_auth_service)],
) -> Response:
    """Rotate the authenticated administrator's password and revoke other sessions."""
    await auth_service.change_password(principal, payload)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
