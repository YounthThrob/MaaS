"""Integration tests for /health/ready database readiness probe (NFR Deployment Elasticity)."""

import asyncio
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


async def _run_migrations(db_url: str) -> None:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")


@pytest.mark.asyncio
async def test_nfr_health_ready_returns_200_and_503_on_db_failure(tmp_path: Path) -> None:
    """NFR: /health/ready returns 200 when DB is reachable and 503 when DB fails."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'ready.db').as_posix()}"
    await _run_migrations(db_url)
    app = create_app(
        Settings(
            database_url=db_url,
            admin_master_token=SecretStr("test-admin-token"),
            models_config="",
            healthcheck_enabled=False,
        )
    )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        ok = await client.get("/health/ready")
        assert ok.status_code == 200
        assert ok.json() == {"status": "ready", "database": "ok"}
        assert "X-Maas-Trace-Id" in ok.headers

        # Simulate broken DB session factory
        class _BrokenSession:
            async def __aenter__(self) -> "_BrokenSession":
                raise RuntimeError("db unavailable")

            async def __aexit__(self, *args: object) -> None:
                return None

        original_factory = app.state.session_factory
        app.state.session_factory = lambda: _BrokenSession()
        try:
            fail = await client.get("/health/ready")
            assert fail.status_code == 503
            assert fail.json() == {"status": "not_ready", "database": "error"}
        finally:
            app.state.session_factory = original_factory
