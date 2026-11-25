"""Unit tests for control-plane Admin Master Token authentication (PRD §5.2)."""

import httpx
import pytest
from fastapi import Depends, FastAPI
from pydantic import SecretStr

from maas_gateway.api.deps import require_admin
from maas_gateway.api.middleware import TraceIdMiddleware
from maas_gateway.core.config import Settings
from maas_gateway.core.errors import register_exception_handlers
from maas_gateway.core.logging import configure_logging


def _build_admin_test_app(master_token: str) -> FastAPI:
    configure_logging("INFO")
    app = FastAPI()
    app.state.settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        admin_master_token=SecretStr(master_token),
    )
    app.add_middleware(TraceIdMiddleware)
    register_exception_handlers(app)

    @app.get("/admin/v1/ping", dependencies=[Depends(require_admin)])
    async def _ping() -> dict[str, str]:
        return {"status": "ok"}

    return app


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer "},
        {"Authorization": "Token valid-master-token"},
    ],
)
async def test_admin_auth_missing_or_malformed_header_returns_401(
    headers: dict[str, str],
) -> None:
    """PRD §5.2: Missing or non-Bearer Authorization header returns 401 invalid_admin_token."""
    app = _build_admin_test_app("valid-master-token")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/admin/v1/ping", headers=headers)

    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "authentication_error"
    assert resp.json()["error"]["code"] == "invalid_admin_token"
    assert resp.headers.get("X-Maas-Trace-Id")


async def test_admin_auth_invalid_token_returns_401_without_leak(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """PRD §5.2: Wrong Bearer token returns 401 and never leaks token in response or logs."""
    submitted_secret = "wrong-secret-token-99999"
    app = _build_admin_test_app("valid-master-token")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/admin/v1/ping",
            headers={"Authorization": f"Bearer {submitted_secret}"},
        )

    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_admin_token"
    assert submitted_secret not in resp.text
    logs = capsys.readouterr().out
    assert submitted_secret not in logs
    assert "valid-master-token" not in logs


async def test_admin_auth_unconfigured_token_returns_401() -> None:
    """PRD §5.2: Empty/unconfigured admin_master_token fails closed with 401."""
    app = _build_admin_test_app("")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/admin/v1/ping",
            headers={"Authorization": "Bearer anything"},
        )

    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_admin_token"


async def test_admin_auth_valid_token_allows_access() -> None:
    """PRD §5.2: Valid Bearer token passes require_admin."""
    app = _build_admin_test_app("valid-master-token")
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get(
            "/admin/v1/ping",
            headers={"Authorization": "Bearer valid-master-token"},
        )

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}
