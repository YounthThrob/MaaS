"""Unit tests for authenticate_virtual_key FastAPI dependency and log context binding (GW-02)."""

import json
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI

from maas_gateway.api.deps import authenticate_virtual_key
from maas_gateway.api.middleware import TraceIdMiddleware
from maas_gateway.core.errors import AuthenticationError, register_exception_handlers
from maas_gateway.core.logging import configure_logging, get_logger
from maas_gateway.modules.gateway import AuthContext, ComplianceLevel


class _StubGatewayService:
    def __init__(self, valid_key: str) -> None:
        self._valid_key = valid_key

    async def authenticate_key(self, raw_key: str) -> AuthContext:
        if raw_key == self._valid_key:
            return AuthContext(
                tenant_id="ten_demo",
                cost_center_id="cc_demo",
                key_id="key_demo",
                allowed_models=("*",),
                max_compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
            )
        raise AuthenticationError("Invalid API key", code="invalid_api_key")


def _build_app(valid_key: str = "sk-maas-11111111111111111111111111111111") -> FastAPI:
    configure_logging("INFO")
    app = FastAPI()
    app.state.gateway_service = _StubGatewayService(valid_key)
    app.add_middleware(TraceIdMiddleware)
    register_exception_handlers(app)

    @app.get("/v1/ping")
    async def _ping(
        auth: Annotated[AuthContext, Depends(authenticate_virtual_key)],
    ) -> dict[str, str]:
        get_logger("test.v1").info("ping_handled")
        return {"tenant_id": auth.tenant_id, "key_id": auth.key_id}

    return app


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer    "},
    ],
)
async def test_gw02_missing_or_malformed_auth_header_returns_401(
    headers: dict[str, str],
) -> None:
    """GW-02: Missing or malformed Authorization header returns 401 invalid_api_key."""
    app = _build_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/v1/ping", headers=headers)

    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "authentication_error"
    assert resp.json()["error"]["code"] == "invalid_api_key"
    assert resp.headers.get("X-Maas-Trace-Id")


async def test_gw02_valid_virtual_key_binds_log_context_without_plaintext_leak(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GW-02: Valid Bearer key binds tenant_id and key_id to structlog without leaking plaintext."""
    valid_key = "sk-maas-22222222222222222222222222222222"
    app = _build_app(valid_key)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/v1/ping", headers={"Authorization": f"Bearer {valid_key}"})

    assert resp.status_code == 200
    assert resp.json() == {"tenant_id": "ten_demo", "key_id": "key_demo"}
    raw_logs = capsys.readouterr().out
    assert valid_key not in raw_logs
    events = [json.loads(line) for line in raw_logs.strip().splitlines() if line.strip()]
    ping_events = [e for e in events if e.get("event") == "ping_handled"]
    assert ping_events
    assert ping_events[-1]["tenant_id"] == "ten_demo"
    assert ping_events[-1]["key_id"] == "key_demo"
    assert "trace_id" in ping_events[-1]
