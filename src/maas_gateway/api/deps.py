"""FastAPI dependency providers for authentication and domain services."""

from typing import cast

from fastapi import Request

from maas_gateway.core.config import Settings
from maas_gateway.core.errors import AuthenticationError
from maas_gateway.core.logging import get_logger
from maas_gateway.core.security import verify_secret_token
from maas_gateway.modules.gateway import GatewayService
from maas_gateway.modules.registry import RegistryService

_BEARER_PREFIX = "Bearer "
_logger = get_logger("maas_gateway.admin_auth")


def _verify_admin_token(request: Request, *, error_code: str) -> None:
    """Validate Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN> using constant-time comparison."""
    settings = cast(Settings, request.app.state.settings)
    expected = settings.admin_master_token.get_secret_value()
    if not expected:
        _logger.warning("admin_auth_failed", reason="master_token_unconfigured")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code=error_code,
        )

    auth_header = request.headers.get("authorization")
    if not auth_header or not auth_header.startswith(_BEARER_PREFIX):
        _logger.warning("admin_auth_failed", reason="missing_or_malformed_header")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code=error_code,
        )

    provided = auth_header[len(_BEARER_PREFIX) :]
    if not verify_secret_token(provided, expected):
        _logger.warning("admin_auth_failed", reason="token_mismatch")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code=error_code,
        )


def require_admin(request: Request) -> None:
    """Admin Master Token guard for /admin/v1/models (error code: invalid_admin_token)."""
    _verify_admin_token(request, error_code="invalid_admin_token")


def require_admin_api_key(request: Request) -> None:
    """Admin Master Token guard for /admin/v1/tenants|cost-centers|keys (invalid_api_key)."""
    _verify_admin_token(request, error_code="invalid_api_key")


def get_registry_service(request: Request) -> RegistryService:
    """Return the singleton RegistryService mounted on app.state."""
    return cast(RegistryService, request.app.state.registry_service)


def get_gateway_service(request: Request) -> GatewayService:
    """Return the singleton GatewayService mounted on app.state."""
    return cast(GatewayService, request.app.state.gateway_service)
