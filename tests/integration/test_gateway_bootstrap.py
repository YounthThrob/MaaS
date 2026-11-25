"""End-to-end integration tests for add-gateway-bootstrap (PRD §5.1, OBS-01, AGENTS §5.5)."""

import asyncio
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import BaseModel

from maas_gateway.core.config import Settings
from maas_gateway.core.errors import PermissionDeniedError
from maas_gateway.main import create_app

HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
REPO_ROOT = Path(__file__).resolve().parents[2]


class _SamplePayload(BaseModel):
    count: int


async def _build_test_app(tmp_path: Path) -> FastAPI:
    db_file = tmp_path / "gateway_bootstrap.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    alembic_cfg = Config(str(REPO_ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, alembic_cfg, "head")

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        database_url=db_url,
        models_config="",
    )
    app = create_app(settings=settings)

    @app.post("/_test/validate")
    async def _validate_endpoint(payload: _SamplePayload) -> dict[str, int]:
        return {"count": payload.count}

    @app.get("/_test/crash")
    async def _crash_endpoint() -> dict[str, str]:
        raise RuntimeError("secret_internal_db_password_leak")

    @app.get("/_test/maas-error")
    async def _maas_error_endpoint() -> dict[str, str]:
        raise PermissionDeniedError("Model not allowed", code="model_not_allowed")

    return app


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Provide an AsyncClient wired to a fresh gateway app with lifespan active."""
    app = await _build_test_app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


async def test_prd51_health_returns_ok_without_auth(client: httpx.AsyncClient) -> None:
    """PRD §5.1: Unauthenticated GET /health returns 200 JSON {"status": "ok"} + trace header."""
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/json")
    assert resp.json() == {"status": "ok"}
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])


async def test_err_not_found_returns_openai_404(client: httpx.AsyncClient) -> None:
    """AGENTS §5.5: Unregistered route returns 404 in OpenAI error format."""
    resp = await client.get("/v1/nonexistent")
    assert resp.status_code == 404
    body = resp.json()
    assert body["error"]["type"] == "invalid_request_error"
    assert body["error"]["code"] == "not_found"
    assert body["error"]["param"] is None
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]


async def test_err_method_not_allowed_returns_openai_405(client: httpx.AsyncClient) -> None:
    """AGENTS §5.5: Unsupported HTTP method returns 405 in OpenAI error format."""
    resp = await client.post("/health")
    assert resp.status_code == 405
    body = resp.json()
    assert body["error"]["type"] == "invalid_request_error"
    assert body["error"]["code"] == "method_not_allowed"
    assert body["error"]["param"] is None


async def test_err_validation_error_returns_openai_400(client: httpx.AsyncClient) -> None:
    """AGENTS §5.5: Parameter validation failure returns 400 OpenAI error with param."""
    resp = await client.post("/_test/validate", json={"count": "not-an-int"})
    assert resp.status_code == 400
    body = resp.json()
    assert body["error"]["type"] == "invalid_request_error"
    assert body["error"]["code"] == "invalid_request"
    assert body["error"]["param"] == "count"
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])


async def test_err_maas_error_returns_openai_format(client: httpx.AsyncClient) -> None:
    """AGENTS §5.5: MaasError subclass maps cleanly to its status and OpenAI error envelope."""
    resp = await client.get("/_test/maas-error")
    assert resp.status_code == 403
    assert resp.json() == {
        "error": {
            "message": "Model not allowed",
            "type": "permission_error",
            "param": None,
            "code": "model_not_allowed",
        }
    }
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])


async def test_err_unhandled_exception_returns_openai_500_without_traceback(
    client: httpx.AsyncClient,
) -> None:
    """AGENTS §5.5: Unhandled internal exception returns 500 without leaking traceback/secrets."""
    resp = await client.get("/_test/crash")
    assert resp.status_code == 500
    assert resp.json() == {
        "error": {
            "message": "Internal server error",
            "type": "server_error",
            "param": None,
            "code": "internal_error",
        }
    }
    assert "secret_internal_db_password_leak" not in resp.text
    assert "Traceback" not in resp.text


async def test_obs01_generates_unique_32hex_trace_id(client: httpx.AsyncClient) -> None:
    """OBS-01: Requests without trace headers receive unique 32-hex X-Maas-Trace-Id values."""
    r1 = await client.get("/health")
    r2 = await client.get("/health")
    t1 = r1.headers["X-Maas-Trace-Id"]
    t2 = r2.headers["X-Maas-Trace-Id"]
    assert HEX32_PATTERN.match(t1)
    assert HEX32_PATTERN.match(t2)
    assert t1 != t2


async def test_obs01_error_responses_include_trace_id_header(client: httpx.AsyncClient) -> None:
    """OBS-01: Both 404 and 500 error responses include a valid X-Maas-Trace-Id header."""
    r404 = await client.get("/v1/missing")
    r500 = await client.get("/_test/crash")
    assert r404.status_code == 404
    assert r500.status_code == 500
    assert HEX32_PATTERN.match(r404.headers["X-Maas-Trace-Id"])
    assert HEX32_PATTERN.match(r500.headers["X-Maas-Trace-Id"])


async def test_obs01_extracts_trace_id_from_valid_traceparent(client: httpx.AsyncClient) -> None:
    """OBS-01: Valid W3C traceparent propagates its 32-hex trace_id to X-Maas-Trace-Id."""
    resp = await client.get(
        "/health",
        headers={"traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"},
    )
    assert resp.status_code == 200
    assert resp.headers["X-Maas-Trace-Id"] == "4bf92f3577b34da6a3ce929d0e0e4736"


async def test_obs01_extracts_and_normalizes_x_request_id(client: httpx.AsyncClient) -> None:
    """OBS-01: Valid X-Request-Id is propagated and normalized to lowercase 32-hex."""
    resp = await client.get(
        "/health",
        headers={"X-Request-Id": "A1B2C3D4E5F60718293A4B5C6D7E8F90"},
    )
    assert resp.status_code == 200
    assert resp.headers["X-Maas-Trace-Id"] == "a1b2c3d4e5f60718293a4b5c6d7e8f90"


async def test_obs01_prefers_traceparent_over_x_request_id(client: httpx.AsyncClient) -> None:
    """OBS-01: Valid traceparent takes precedence over valid X-Request-Id."""
    resp = await client.get(
        "/health",
        headers={
            "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
            "X-Request-Id": "a1b2c3d4e5f60718293a4b5c6d7e8f90",
        },
    )
    assert resp.status_code == 200
    assert resp.headers["X-Maas-Trace-Id"] == "4bf92f3577b34da6a3ce929d0e0e4736"


@pytest.mark.parametrize(
    "headers",
    [
        {"traceparent": "malformed"},
        {"traceparent": "00-00000000000000000000000000000000-00f067aa0ba902b7-01"},
        {"X-Request-Id": "req-not-hex"},
    ],
)
async def test_obs01_invalid_or_zero_trace_headers_fallback_to_new_id(
    client: httpx.AsyncClient,
    headers: dict[str, str],
) -> None:
    """OBS-01: Malformed or all-zero trace headers safely fall back to a newly generated ID."""
    resp = await client.get("/health", headers=headers)
    assert resp.status_code == 200
    trace_id = resp.headers["X-Maas-Trace-Id"]
    assert HEX32_PATTERN.match(trace_id)
    assert trace_id != "0" * 32
