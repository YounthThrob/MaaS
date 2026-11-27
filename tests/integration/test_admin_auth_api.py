"""Integration tests for admin login, session lifecycle, and credential isolation (GW-02)."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import update

from maas_gateway.core.clock import Clock
from maas_gateway.core.config import Settings
from maas_gateway.main import create_app
from maas_gateway.modules.gateway.models import AdminUserORM


class MutableClock(Clock):
    """Injectable UTC clock for testing session expiry deterministically."""

    def __init__(self, initial: datetime) -> None:
        self._now = initial

    def now(self) -> datetime:
        return self._now

    def advance(self, delta: timedelta) -> None:
        self._now = self._now + delta


def _run_alembic_upgrade(db_url: str) -> None:
    alembic_cfg = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")


async def _make_settings(tmp_path: Path) -> Settings:
    db_path = tmp_path / "admin_auth.db"
    db_url = f"sqlite+aiosqlite:///{db_path.as_posix()}"
    await asyncio.to_thread(_run_alembic_upgrade, db_url)
    return Settings(
        database_url=db_url,
        models_config="",
        healthcheck_enabled=False,
        admin_master_token=SecretStr("master-secret-token"),
        admin_bootstrap_username="admin",
        admin_bootstrap_password=SecretStr("AdminPass123!"),
        admin_bootstrap_display_name="林默",
        admin_session_ttl_seconds=28800,
        admin_short_session_ttl_seconds=7200,
        key_hash_salt=SecretStr("test-salt-value"),
    )


@pytest.mark.asyncio
async def test_gw02_admin_login_session_me_logout_and_expiry(tmp_path: Path) -> None:
    """GW-02: login issues revocable session, authenticates /admin/v1/*, and enforces expiry."""
    clock = MutableClock(datetime(2026, 11, 27, 4, 0, 0, tzinfo=timezone.utc))
    app = create_app(settings=await _make_settings(tmp_path), clock=clock)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Successful login with remember_me=True (8h TTL)
            login_resp = await client.post(
                "/admin/v1/auth/login",
                json={"username": "admin", "password": "AdminPass123!", "remember_me": True},
            )
            assert login_resp.status_code == 200
            body = login_resp.json()
            assert body["access_token"].startswith("adm-maas-")
            assert body["token_type"] == "bearer"
            assert body["expires_in"] == 28800
            assert body["user"]["username"] == "admin"
            assert body["user"]["display_name"] == "林默"
            assert "password_hash" not in body["user"]
            assert body["user"]["last_login_at"] is not None

            session_headers = {"Authorization": f"Bearer {body['access_token']}"}

            # 2. Session token works on /admin/v1/auth/me and protected management endpoints
            me_resp = await client.get("/admin/v1/auth/me", headers=session_headers)
            assert me_resp.status_code == 200
            assert me_resp.json()["username"] == "admin"

            models_resp = await client.get("/admin/v1/models", headers=session_headers)
            assert models_resp.status_code == 200

            tenants_resp = await client.get("/admin/v1/tenants", headers=session_headers)
            assert tenants_resp.status_code == 200

            # 3. Logout revokes session immediately
            logout_resp = await client.post("/admin/v1/auth/logout", headers=session_headers)
            assert logout_resp.status_code == 204

            after_logout = await client.get("/admin/v1/auth/me", headers=session_headers)
            assert after_logout.status_code == 401
            assert after_logout.json()["error"]["code"] == "invalid_admin_token"

            # 4. Short session (remember_me=False -> 2h) expires when clock advances
            short_resp = await client.post(
                "/admin/v1/auth/login",
                json={"username": "admin", "password": "AdminPass123!", "remember_me": False},
            )
            assert short_resp.status_code == 200
            assert short_resp.json()["expires_in"] == 7200
            short_headers = {"Authorization": f"Bearer {short_resp.json()['access_token']}"}

            clock.advance(timedelta(seconds=7201))
            expired_resp = await client.get("/admin/v1/auth/me", headers=short_headers)
            assert expired_resp.status_code == 401


@pytest.mark.asyncio
async def test_gw02_admin_login_rejects_invalid_and_disabled_accounts(tmp_path: Path) -> None:
    """GW-02: wrong password, unknown username, and disabled account all return HTTP 401."""
    clock = MutableClock(datetime(2026, 11, 27, 4, 0, 0, tzinfo=timezone.utc))
    app = create_app(settings=await _make_settings(tmp_path), clock=clock)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bad_pass = await client.post(
                "/admin/v1/auth/login",
                json={"username": "admin", "password": "wrong-password"},
            )
            assert bad_pass.status_code == 401
            assert bad_pass.json()["error"]["code"] == "invalid_credentials"

            bad_user = await client.post(
                "/admin/v1/auth/login",
                json={"username": "nobody", "password": "AdminPass123!"},
            )
            assert bad_user.status_code == 401
            assert bad_user.json()["error"]["code"] == "invalid_credentials"

            # Disable admin account directly in DB and verify login is blocked
            async with app.state.session_factory() as db:
                await db.execute(
                    update(AdminUserORM)
                    .where(AdminUserORM.username == "admin")
                    .values(status="disabled")
                )
                await db.commit()

            disabled_resp = await client.post(
                "/admin/v1/auth/login",
                json={"username": "admin", "password": "AdminPass123!"},
            )
            assert disabled_resp.status_code == 401
            assert disabled_resp.json()["error"]["code"] == "admin_account_disabled"


@pytest.mark.asyncio
async def test_gw02_admin_change_password_and_credential_isolation(tmp_path: Path) -> None:
    """GW-02: change-password revokes sibling sessions; adm-maas-* and sk-maas-* stay isolated."""
    clock = MutableClock(datetime(2026, 11, 27, 4, 0, 0, tzinfo=timezone.utc))
    app = create_app(settings=await _make_settings(tmp_path), clock=clock)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Create two sessions
            s1 = (
                await client.post(
                    "/admin/v1/auth/login",
                    json={"username": "admin", "password": "AdminPass123!"},
                )
            ).json()["access_token"]
            s2 = (
                await client.post(
                    "/admin/v1/auth/login",
                    json={"username": "admin", "password": "AdminPass123!"},
                )
            ).json()["access_token"]

            # Change password using s1 -> s2 must be revoked, s1 stays valid
            cp_resp = await client.post(
                "/admin/v1/auth/change-password",
                headers={"Authorization": f"Bearer {s1}"},
                json={
                    "current_password": "AdminPass123!",
                    "new_password": "NewSecurePassword456!",
                },
            )
            assert cp_resp.status_code == 204
            assert (
                await client.get("/admin/v1/auth/me", headers={"Authorization": f"Bearer {s1}"})
            ).status_code == 200
            assert (
                await client.get("/admin/v1/auth/me", headers={"Authorization": f"Bearer {s2}"})
            ).status_code == 401

            # Old password rejected, new password succeeds
            assert (
                await client.post(
                    "/admin/v1/auth/login",
                    json={"username": "admin", "password": "AdminPass123!"},
                )
            ).status_code == 401
            assert (
                await client.post(
                    "/admin/v1/auth/login",
                    json={"username": "admin", "password": "NewSecurePassword456!"},
                )
            ).status_code == 200

            # Control-plane session token MUST be rejected on data-plane /v1/chat/completions
            dp_resp = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {s1}"},
                json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert dp_resp.status_code == 401

            # Data-plane virtual key MUST be rejected on /admin/v1/auth/me
            vk_resp = await client.get(
                "/admin/v1/auth/me",
                headers={"Authorization": "Bearer sk-maas-00001111222233334444555566667777"},
            )
            assert vk_resp.status_code == 401

            # Master token backward compatibility on /admin/v1/auth/me
            master_resp = await client.get(
                "/admin/v1/auth/me",
                headers={"Authorization": "Bearer master-secret-token"},
            )
            assert master_resp.status_code == 200
            assert master_resp.json()["id"] == "adm_master"
