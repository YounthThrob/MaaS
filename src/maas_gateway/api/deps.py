"""FastAPI dependency providers for authentication and domain services."""

import hmac
from typing import cast

from fastapi import Request

from maas_gateway.core.config import Settings
from maas_gateway.core.errors import AuthenticationError
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.registry import RegistryService

_BEARER_PREFIX = "Bearer "
_logger = get_logger("maas_gateway.admin_auth")


def require_admin(request: Request) -> None:
    """Validate Authorization: Bearer <MAAS_ADMIN_MASTER_TOKEN> using constant-time comparison."""
    settings = cast(Settings, request.app.state.settings)
    expected = settings.admin_master_token.get_secret_value()
    if not expected:
        _logger.warning("admin_auth_failed", reason="master_token_unconfigured")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code="invalid_admin_token",
        )

    auth_header = request.headers.get("authorization")
    if not auth_header or not auth_header.startswith(_BEARER_PREFIX):
        _logger.warning("admin_auth_failed", reason="missing_or_malformed_header")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code="invalid_admin_token",
        )

    provided = auth_header[len(_BEARER_PREFIX) :]
    if not provided or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        _logger.warning("admin_auth_failed", reason="token_mismatch")
        raise AuthenticationError(
            "Invalid or missing admin token",
            code="invalid_admin_token",
        )


def get_registry_service(request: Request) -> RegistryService:
    """Return the singleton RegistryService mounted on app.state."""
    return cast(RegistryService, request.app.state.registry_service)
