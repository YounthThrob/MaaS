"""Integration tests for async SQLite engine bootstrap and Alembic migration runner."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from maas_gateway.core.db import Base, create_engine_and_sessionmaker


async def test_sqlite_engine_creates_parent_dir_and_executes_query(tmp_path: Path) -> None:
    """Verify file-backed SQLite engine creates missing parent directory and connects cleanly."""
    db_file = tmp_path / "nested" / "maas_test.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"

    engine, session_factory = create_engine_and_sessionmaker(db_url)
    try:
        assert db_file.parent.is_dir()
        async with session_factory() as session:
            result = await session.execute(text("SELECT 1"))
            assert result.scalar_one() == 1
    finally:
        await engine.dispose()


def test_alembic_upgrade_head_on_temp_sqlite(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify alembic upgrade head succeeds against a fresh temporary SQLite database."""
    db_file = tmp_path / "alembic_test" / "maas.db"
    db_url = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("MAAS_DATABASE_URL", db_url)

    repo_root = Path(__file__).resolve().parents[2]
    alembic_cfg = Config(str(repo_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(repo_root / "migrations"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")
    assert db_file.exists()
    assert Base.metadata is not None
