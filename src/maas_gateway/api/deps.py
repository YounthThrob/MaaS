"""FastAPI dependency providers for authentication and domain services."""

from typing import cast

import structlog
from fastapi import Request

from maas_gateway.core.config import Settings
from maas_gateway.core.errors import AuthenticationError
from maas_gateway.core.logging import get_logger
from maas_gateway.core.security import ADMIN_SESSION_PREFIX, verify_secret_token
from maas_gateway.modules.billing import BillingService
from maas_gateway.modules.gateway import (
    AdminAuthService,
    AdminPrincipal,
    AuthContext,
    GatewayService,
)
from maas_gateway.modules.observability import ObservabilityService
from maas_gateway.modules.registry import ModelHealthChecker, RegistryService
from maas_gateway.modules.router import RouterService
from maas_gateway.pipeline import ChatPipeline

_BEARER_PREFIX = "Bearer "
_logger = get_logger("maas_gateway.admin_auth")


def get_admin_auth_service(request: Request) -> AdminAuthService:
    """Return the singleton AdminAuthService mounted on app.state."""
    return cast(AdminAuthService, request.app.state.admin_auth_service)


async def _verify_admin_token(request: Request, *, error_code: str) -> AdminPrincipal:
    """Validate either a short-lived adm-maas-* session token or MAAS_ADMIN_MASTER_TOKEN."""
    auth_header = request.headers.get("authorization")
    if not auth_header or not auth_header.startswith(_BEARER_PREFIX):
        _logger.warning("admin_auth_failed", reason="missing_or_malformed_header")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code=error_code,
        )

    provided = auth_header[len(_BEARER_PREFIX) :].strip()
    if not provided:
        _logger.warning("admin_auth_failed", reason="empty_token")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code=error_code,
        )

    if provided.startswith(ADMIN_SESSION_PREFIX):
        auth_service = get_admin_auth_service(request)
        principal = await auth_service.authenticate_session(provided, error_code=error_code)
        request.state.admin_principal = principal
        return principal

    settings = cast(Settings, request.app.state.settings)
    expected = settings.admin_master_token.get_secret_value()
    if not expected:
        _logger.warning("admin_auth_failed", reason="master_token_unconfigured")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code=error_code,
        )

    if not verify_secret_token(provided, expected):
        _logger.warning("admin_auth_failed", reason="token_mismatch")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code=error_code,
        )

    principal = AdminPrincipal(
        auth_type="master_token",
        user_id="adm_master",
        username="master",
        display_name="Master Token",
        role="super_admin",
        session_id=None,
    )
    request.state.admin_principal = principal
    return principal


async def require_admin(request: Request) -> AdminPrincipal:
    """Control-plane guard for /admin/v1/* (error code: invalid_admin_token)."""
    return await _verify_admin_token(request, error_code="invalid_admin_token")


async def require_admin_api_key(request: Request) -> AdminPrincipal:
    """Control-plane guard for /admin/v1/tenants|cost-centers|keys (invalid_api_key)."""
    return await _verify_admin_token(request, error_code="invalid_api_key")


def get_registry_service(request: Request) -> RegistryService:
    """Return the singleton RegistryService mounted on app.state."""
    return cast(RegistryService, request.app.state.registry_service)


def get_health_checker(request: Request) -> ModelHealthChecker:
    """Return the singleton ModelHealthChecker mounted on app.state."""
    return cast(ModelHealthChecker, request.app.state.health_checker)


def get_gateway_service(request: Request) -> GatewayService:
    """Return the singleton GatewayService mounted on app.state."""
    return cast(GatewayService, request.app.state.gateway_service)


def get_chat_pipeline(request: Request) -> ChatPipeline:
    """Return the singleton ChatPipeline mounted on app.state."""
    return cast(ChatPipeline, request.app.state.chat_pipeline)


def get_router_service(request: Request) -> RouterService:
    """Return the singleton RouterService mounted on app.state."""
    return cast(RouterService, request.app.state.router_service)


def get_billing_service(request: Request) -> BillingService:
    """Return the singleton BillingService mounted on app.state."""
    return cast(BillingService, request.app.state.billing_service)


def get_observability_service(request: Request) -> ObservabilityService:
    """Return the singleton ObservabilityService mounted on app.state."""
    return cast(ObservabilityService, request.app.state.observability_service)


async def authenticate_virtual_key(request: Request) -> AuthContext:
    """Authenticate data-plane requests via Authorization: Bearer <virtual_key> (GW-02, GW-03)."""
    auth_header = request.headers.get("authorization")
    if not auth_header or not auth_header.startswith(_BEARER_PREFIX):
        raise AuthenticationError("Invalid API key", code="invalid_api_key")

    raw_key = auth_header[len(_BEARER_PREFIX) :].strip()
    if not raw_key:
        raise AuthenticationError("Invalid API key", code="invalid_api_key")

    gateway = get_gateway_service(request)
    auth_ctx = await gateway.authenticate_key(raw_key)
    structlog.contextvars.bind_contextvars(
        tenant_id=auth_ctx.tenant_id,
        key_id=auth_ctx.key_id,
    )
    return auth_ctx
