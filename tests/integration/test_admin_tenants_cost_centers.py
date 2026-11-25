"""Integration tests for tenant and cost center control-plane APIs (GW-01)."""

import asyncio
import re
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-token-gw01"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture
async def client(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    """Provide an AsyncClient wired to a fresh migrated SQLite gateway."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'tenants_cc.db').as_posix()}"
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
        key_hash_salt=SecretStr("test-salt-gw01"),
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


async def test_gw01_create_and_list_tenants(client: httpx.AsyncClient) -> None:
    """GW-01: Create tenants and paginate them with limit + cursor."""
    r1 = await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "rd-team"})
    assert r1.status_code == 201
    assert HEX32_PATTERN.match(r1.headers["X-Maas-Trace-Id"])
    t1 = r1.json()
    assert t1["id"].startswith("ten_")
    assert t1["status"] == "active"
    assert t1["default_compliance_level"] == "L1_PUBLIC"

    r2 = await client.post(
        "/admin/v1/tenants",
        headers=ADMIN_HEADERS,
        json={"name": "sec-team", "default_compliance_level": "L3_CONFIDENTIAL"},
    )
    assert r2.status_code == 201
    t2 = r2.json()

    page1 = await client.get("/admin/v1/tenants?limit=1", headers=ADMIN_HEADERS)
    assert page1.status_code == 200
    assert HEX32_PATTERN.match(page1.headers["X-Maas-Trace-Id"])
    b1 = page1.json()
    assert len(b1["data"]) == 1
    assert b1["has_more"] is True
    assert b1["next_cursor"]

    page2 = await client.get(
        f"/admin/v1/tenants?limit=1&cursor={b1['next_cursor']}",
        headers=ADMIN_HEADERS,
    )
    assert page2.status_code == 200
    b2 = page2.json()
    assert len(b2["data"]) == 1
    assert b2["has_more"] is False
    assert {b1["data"][0]["id"], b2["data"][0]["id"]} == {t1["id"], t2["id"]}

    bad_cursor = await client.get("/admin/v1/tenants?cursor=!!!bad!!!", headers=ADMIN_HEADERS)
    assert bad_cursor.status_code == 400
    assert bad_cursor.json()["error"]["code"] == "invalid_cursor"


async def test_gw01_create_cost_center_and_isolate_by_tenant(client: httpx.AsyncClient) -> None:
    """GW-01: Create cost centers and verify strict tenant_id isolation on list."""
    ten_a = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "tenant-a"})
    ).json()["id"]
    ten_b = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "tenant-b"})
    ).json()["id"]

    cc_a_resp = await client.post(
        "/admin/v1/cost-centers",
        headers=ADMIN_HEADERS,
        json={"tenant_id": ten_a, "name": "cc-ai", "monthly_budget": "1000.00000000"},
    )
    assert cc_a_resp.status_code == 201
    cc_a = cc_a_resp.json()
    assert cc_a["id"].startswith("cc_")
    assert cc_a["monthly_budget"] == "1000.00000000"
    assert cc_a["current_spend"] == "0.00000000"
    assert cc_a["limit_action"] == "hard_limit"

    cc_b_resp = await client.post(
        "/admin/v1/cost-centers",
        headers=ADMIN_HEADERS,
        json={"tenant_id": ten_b, "name": "cc-other"},
    )
    assert cc_b_resp.status_code == 201

    list_a = await client.get(
        f"/admin/v1/cost-centers?tenant_id={ten_a}",
        headers=ADMIN_HEADERS,
    )
    assert list_a.status_code == 200
    data_a = list_a.json()["data"]
    assert len(data_a) == 1
    assert data_a[0]["id"] == cc_a["id"]
    assert data_a[0]["tenant_id"] == ten_a


async def test_gw01_create_cost_center_missing_tenant_returns_404(
    client: httpx.AsyncClient,
) -> None:
    """GW-01: Creating a cost center for a nonexistent tenant returns 404 tenant_not_found."""
    resp = await client.post(
        "/admin/v1/cost-centers",
        headers=ADMIN_HEADERS,
        json={"tenant_id": "ten_nonexistent", "name": "cc-orphan"},
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["type"] == "invalid_request_error"
    assert resp.json()["error"]["code"] == "tenant_not_found"
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/admin/v1/tenants"),
        ("POST", "/admin/v1/tenants"),
        ("GET", "/admin/v1/cost-centers"),
        ("POST", "/admin/v1/keys"),
    ],
)
async def test_gw01_admin_endpoints_reject_missing_or_invalid_token(
    client: httpx.AsyncClient,
    method: str,
    path: str,
) -> None:
    """GW-01: Missing or invalid Admin Master Token returns 401 invalid_api_key."""
    r_missing = await client.request(method, path)
    assert r_missing.status_code == 401
    assert r_missing.json()["error"]["type"] == "authentication_error"
    assert r_missing.json()["error"]["code"] == "invalid_api_key"
    assert HEX32_PATTERN.match(r_missing.headers["X-Maas-Trace-Id"])

    r_wrong = await client.request(
        method,
        path,
        headers={"Authorization": "Bearer wrong-admin-token"},
    )
    assert r_wrong.status_code == 401
    assert r_wrong.json()["error"]["code"] == "invalid_api_key"
