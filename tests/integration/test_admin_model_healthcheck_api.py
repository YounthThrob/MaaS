"""Integration tests for POST /admin/v1/models/{model_id}/healthcheck (REG-05, PRD §5.2)."""

import asyncio
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import respx
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-token-manual-hc"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


async def _make_client(
    tmp_path: Path,
    *,
    name: str = "admin_hc.db",
) -> AsyncIterator[httpx.AsyncClient]:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}"
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        database_url=db_url,
        models_config="",
        admin_master_token=SecretStr(ADMIN_TOKEN),
        key_hash_salt=SecretStr("admin-hc-salt"),
        healthcheck_enabled=False,
        healthcheck_timeout_seconds=1.0,
        healthcheck_failure_threshold=3,
        healthcheck_recovery_threshold=1,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


async def _register_model(
    client: httpx.AsyncClient,
    *,
    model_id: str = "qwen-14b-private",
    api_base: str = "http://127.0.0.1:8010/v1",
    health_status: str = "degraded",
) -> None:
    resp = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": model_id,
            "provider": "vllm",
            "upstream_model": model_id,
            "api_base": api_base,
            "context_window": 8192,
            "max_output_tokens": 4096,
            "capabilities": {
                "chat": True,
                "streaming": True,
                "tool_calling": True,
                "json_schema": True,
                "vision": False,
                "reasoning": False,
            },
            "quality_tier": 4,
            "baseline_ttft_ms": 300,
            "deployment_region": "cn-local",
            "deployment_type": "private_gpu",
            "compliance_level": "L3_CONFIDENTIAL",
            "health_status": health_status,
        },
    )
    assert resp.status_code == 201


async def test_reg05_admin_manual_healthcheck_returns_200_and_updates_status(
    tmp_path: Path,
) -> None:
    """REG-05: manual healthcheck on degraded model recovers it to active and returns 200."""
    async for client in _make_client(tmp_path, name="manual_ok.db"):
        await _register_model(client, health_status="degraded")

        with respx.mock(assert_all_called=True) as mock:
            mock.get("http://127.0.0.1:8010/v1/models").mock(
                return_value=httpx.Response(200, json={"object": "list", "data": []})
            )
            resp = await client.post(
                "/admin/v1/models/qwen-14b-private/healthcheck",
                headers=ADMIN_HEADERS,
            )

        assert resp.status_code == 200
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        body = resp.json()
        assert body["model_id"] == "qwen-14b-private"
        assert body["healthy"] is True
        assert body["previous_status"] == "degraded"
        assert body["health_status"] == "active"
        assert body["latency_ms"] >= 0
        assert body["checked_at"]
        assert body["error"] is None

        # Verify persisted status via GET /admin/v1/models/{model_id}
        detail = await client.get("/admin/v1/models/qwen-14b-private", headers=ADMIN_HEADERS)
        assert detail.status_code == 200
        assert detail.json()["health_status"] == "active"


async def test_reg05_admin_manual_healthcheck_keeps_disabled_status(tmp_path: Path) -> None:
    """REG-05: manual healthcheck on disabled model reports healthy=True but stays disabled."""
    async for client in _make_client(tmp_path, name="manual_disabled.db"):
        await _register_model(client, health_status="disabled")

        with respx.mock(assert_all_called=True) as mock:
            mock.get("http://127.0.0.1:8010/v1/models").mock(
                return_value=httpx.Response(200, json={"object": "list", "data": []})
            )
            resp = await client.post(
                "/admin/v1/models/qwen-14b-private/healthcheck",
                headers=ADMIN_HEADERS,
            )

        assert resp.status_code == 200
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        body = resp.json()
        assert body["healthy"] is True
        assert body["previous_status"] == "disabled"
        assert body["health_status"] == "disabled"

        detail = await client.get("/admin/v1/models/qwen-14b-private", headers=ADMIN_HEADERS)
        assert detail.json()["health_status"] == "disabled"


async def test_reg05_admin_manual_healthcheck_missing_model_returns_404(tmp_path: Path) -> None:
    """REG-05: manual healthcheck for unknown model returns 404 model_not_found."""
    async for client in _make_client(tmp_path, name="manual_404.db"):
        resp = await client.post(
            "/admin/v1/models/missing-model/healthcheck",
            headers=ADMIN_HEADERS,
        )
        assert resp.status_code == 404
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        body = resp.json()
        assert body["error"]["type"] == "invalid_request_error"
        assert body["error"]["code"] == "model_not_found"


async def test_reg05_admin_manual_healthcheck_unauthorized_returns_401(tmp_path: Path) -> None:
    """REG-05: missing or wrong admin token returns 401 invalid_admin_token without probing."""
    async for client in _make_client(tmp_path, name="manual_401.db"):
        await _register_model(client, health_status="active")

        with respx.mock(assert_all_called=False) as mock:
            route = mock.get("http://127.0.0.1:8010/v1/models").mock(
                return_value=httpx.Response(200)
            )
            r_missing = await client.post("/admin/v1/models/qwen-14b-private/healthcheck")
            r_wrong = await client.post(
                "/admin/v1/models/qwen-14b-private/healthcheck",
                headers={"Authorization": "Bearer wrong-token"},
            )

        assert route.call_count == 0
        for r in (r_missing, r_wrong):
            assert r.status_code == 401
            assert HEX32_PATTERN.match(r.headers["X-Maas-Trace-Id"])
            body = r.json()
            assert body["error"]["type"] == "authentication_error"
            assert body["error"]["code"] == "invalid_admin_token"
