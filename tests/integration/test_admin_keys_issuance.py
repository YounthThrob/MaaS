"""Integration tests for virtual key issuance, permissions, masking, and revocation (GW-02/03)."""

import asyncio
import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import text

from maas_gateway.core.config import Settings
from maas_gateway.core.security import hash_virtual_key
from maas_gateway.main import create_app
from maas_gateway.modules.gateway import GatewayService, KeyStatus

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-token-keys"
KEY_SALT = "test-key-salt-value"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


@pytest.fixture
async def app_and_client(
    tmp_path: Path,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """Provide both the FastAPI app and an AsyncClient on an isolated migrated SQLite DB."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'keys_test.db').as_posix()}"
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
        key_hash_salt=SecretStr(KEY_SALT),
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield app, ac


async def _seed_tenant_and_cc(
    client: httpx.AsyncClient,
    tenant_name: str = "ten-alpha",
    default_compliance: str = "L2_INTERNAL",
) -> tuple[str, str]:
    ten_resp = await client.post(
        "/admin/v1/tenants",
        headers=ADMIN_HEADERS,
        json={"name": tenant_name, "default_compliance_level": default_compliance},
    )
    assert ten_resp.status_code == 201
    tenant_id = str(ten_resp.json()["id"])

    cc_resp = await client.post(
        "/admin/v1/cost-centers",
        headers=ADMIN_HEADERS,
        json={"tenant_id": tenant_id, "name": f"cc-{tenant_name}"},
    )
    assert cc_resp.status_code == 201
    cost_center_id = str(cc_resp.json()["id"])
    return tenant_id, cost_center_id


async def test_gw02_issue_virtual_key_hashes_secret_and_masks_on_list(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GW-02: Plaintext api_key is returned once, never stored in DB, logs, or list response."""
    app, client = app_and_client
    tenant_id, cc_id = await _seed_tenant_and_cc(client)

    issue_resp = await client.post(
        "/admin/v1/keys",
        headers=ADMIN_HEADERS,
        json={"tenant_id": tenant_id, "cost_center_id": cc_id, "name": "ci-bot"},
    )
    assert issue_resp.status_code == 201
    assert HEX32_PATTERN.match(issue_resp.headers["X-Maas-Trace-Id"])
    issued = issue_resp.json()
    plaintext = issued["api_key"]
    assert issued["id"].startswith("key_")
    assert plaintext.startswith("sk-maas-")
    assert issued["key_prefix"] == f"{plaintext[:12]}..."
    assert "key_hash" not in issued

    # Verify DB stores hash only, never plaintext
    async with app.state.session_factory() as session:
        row = (
            await session.execute(
                text("SELECT key_hash, key_prefix FROM virtual_keys WHERE id = :id"),
                {"id": issued["id"]},
            )
        ).one()
        assert row[0] == hash_virtual_key(plaintext, KEY_SALT)
        assert row[0] != plaintext
        assert plaintext not in str(row)

    # Verify list endpoint returns masked prefix and omits api_key / key_hash
    list_resp = await client.get(
        f"/admin/v1/keys?tenant_id={tenant_id}",
        headers=ADMIN_HEADERS,
    )
    assert list_resp.status_code == 200
    items = list_resp.json()["data"]
    assert len(items) == 1
    assert items[0]["key_prefix"] == issued["key_prefix"]
    assert "api_key" not in items[0]
    assert "key_hash" not in items[0]
    assert plaintext not in list_resp.text

    # Verify logs never contain plaintext key
    logs = capsys.readouterr().out
    assert plaintext not in logs
    assert issued["id"] in logs


async def test_gw02_issue_key_rejects_missing_or_cross_tenant_cost_center(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-02: Missing cost center returns 404; cross-tenant cost center returns 400."""
    _, client = app_and_client
    ten_a, _ = await _seed_tenant_and_cc(client, "tenant-a")
    _, cc_b = await _seed_tenant_and_cc(client, "tenant-b")

    mismatch = await client.post(
        "/admin/v1/keys",
        headers=ADMIN_HEADERS,
        json={"tenant_id": ten_a, "cost_center_id": cc_b},
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["error"]["type"] == "invalid_request_error"
    assert mismatch.json()["error"]["code"] == "cost_center_tenant_mismatch"

    missing_cc = await client.post(
        "/admin/v1/keys",
        headers=ADMIN_HEADERS,
        json={"tenant_id": ten_a, "cost_center_id": "cc_nonexistent"},
    )
    assert missing_cc.status_code == 404
    assert missing_cc.json()["error"]["code"] == "cost_center_not_found"

    missing_tenant = await client.post(
        "/admin/v1/keys",
        headers=ADMIN_HEADERS,
        json={"tenant_id": "ten_nonexistent", "cost_center_id": cc_b},
    )
    assert missing_tenant.status_code == 404
    assert missing_tenant.json()["error"]["code"] == "tenant_not_found"


async def test_gw03_issue_key_with_full_permissions_and_limits(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-03: Issue key with explicit permissions/limits and verify tenant compliance fallback."""
    _, client = app_and_client
    tenant_id, cc_id = await _seed_tenant_and_cc(client, default_compliance="L2_INTERNAL")
    future_expiry = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()

    resp = await client.post(
        "/admin/v1/keys",
        headers=ADMIN_HEADERS,
        json={
            "tenant_id": tenant_id,
            "cost_center_id": cc_id,
            "allowed_models": ["qwen-14b-private"],
            "max_compliance_level": "L3_CONFIDENTIAL",
            "rpm_limit": 60,
            "tpm_limit": 100000,
            "key_budget": "50.00000000",
            "expires_at": future_expiry,
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["allowed_models"] == ["qwen-14b-private"]
    assert body["max_compliance_level"] == "L3_CONFIDENTIAL"
    assert body["rpm_limit"] == 60
    assert body["tpm_limit"] == 100000
    assert body["key_budget"] == "50.00000000"
    assert body["status"] == "active"

    # Default compliance inherits tenant default_compliance_level
    inherited = await client.post(
        "/admin/v1/keys",
        headers=ADMIN_HEADERS,
        json={"tenant_id": tenant_id, "cost_center_id": cc_id},
    )
    assert inherited.status_code == 201
    assert inherited.json()["max_compliance_level"] == "L2_INTERNAL"


async def test_gw03_issue_key_rejects_invalid_config_and_past_expiry(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-03: Invalid allowed_models, non-positive limits, or past expires_at return 400."""
    _, client = app_and_client
    tenant_id, cc_id = await _seed_tenant_and_cc(client)
    past_expiry = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()

    invalid_cases = [
        {"allowed_models": []},
        {"rpm_limit": 0},
        {"tpm_limit": -10},
        {"key_budget": "-1.00"},
        {"expires_at": past_expiry},
    ]
    for extra in invalid_cases:
        resp = await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={"tenant_id": tenant_id, "cost_center_id": cc_id, **extra},
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["type"] == "invalid_request_error"
        assert resp.json()["error"]["code"] == "invalid_key_config"


async def test_gw03_revoke_active_key_updates_status(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-03: Revoking an active key transitions status to revoked and triggers callback."""
    app, client = app_and_client
    tenant_id, cc_id = await _seed_tenant_and_cc(client)
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={"tenant_id": tenant_id, "cost_center_id": cc_id},
        )
    ).json()

    invalidated_hashes: list[str] = []
    gateway: GatewayService = app.state.gateway_service
    gateway.set_on_key_revoked(invalidated_hashes.append)

    rev_resp = await client.post(
        f"/admin/v1/keys/{issued['id']}/revoke",
        headers=ADMIN_HEADERS,
    )
    assert rev_resp.status_code == 200
    assert rev_resp.json()["status"] == "revoked"
    assert invalidated_hashes == [hash_virtual_key(issued["api_key"], KEY_SALT)]

    list_resp = await client.get(
        f"/admin/v1/keys?tenant_id={tenant_id}",
        headers=ADMIN_HEADERS,
    )
    assert list_resp.json()["data"][0]["status"] == "revoked"


async def test_gw03_revoke_already_revoked_key_is_idempotent(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-03: Repeated revoke calls on an already revoked key idempotently return 200."""
    _, client = app_and_client
    tenant_id, cc_id = await _seed_tenant_and_cc(client)
    key_id = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={"tenant_id": tenant_id, "cost_center_id": cc_id},
        )
    ).json()["id"]

    r1 = await client.post(f"/admin/v1/keys/{key_id}/revoke", headers=ADMIN_HEADERS)
    r2 = await client.post(f"/admin/v1/keys/{key_id}/revoke", headers=ADMIN_HEADERS)
    assert r1.status_code == 200 and r1.json()["status"] == "revoked"
    assert r2.status_code == 200 and r2.json()["status"] == "revoked"


async def test_gw03_revoke_missing_key_returns_404(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-03: Revoking a nonexistent key returns 404 key_not_found."""
    _, client = app_and_client
    resp = await client.post("/admin/v1/keys/key_missing/revoke", headers=ADMIN_HEADERS)
    assert resp.status_code == 404
    assert resp.json()["error"]["type"] == "invalid_request_error"
    assert resp.json()["error"]["code"] == "key_not_found"


async def test_gw02_get_key_by_hash_returns_auth_record(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-02: GatewayService.get_key_by_hash returns immutable auth record for data-plane use."""
    app, client = app_and_client
    tenant_id, cc_id = await _seed_tenant_and_cc(client)
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": tenant_id,
                "cost_center_id": cc_id,
                "allowed_models": ["qwen-14b-private"],
            },
        )
    ).json()

    gateway: GatewayService = app.state.gateway_service
    key_hash = hash_virtual_key(issued["api_key"], KEY_SALT)
    record = await gateway.get_key_by_hash(key_hash)
    assert record is not None
    assert record.id == issued["id"]
    assert record.tenant_id == tenant_id
    assert record.cost_center_id == cc_id
    assert record.allowed_models == ("qwen-14b-private",)
    assert record.status is KeyStatus.ACTIVE
    assert await gateway.get_key_by_hash("0" * 64) is None
