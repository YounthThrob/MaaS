"""Unit tests for PostgreSQL engine pooling and production deployment manifests (NFR)."""

from pathlib import Path

import yaml

from maas_gateway.core.db import build_engine_kwargs

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_nfr_db_engine_kwargs_applies_pooling_for_postgres_and_skips_for_sqlite() -> None:
    """NFR: PostgreSQL URLs receive pool_size/max_overflow/pool_pre_ping; SQLite omits them."""
    pg_kwargs = build_engine_kwargs(
        "postgresql+asyncpg://maas:pass@postgres:5432/maas",
        pool_size=20,
        max_overflow=30,
        pool_pre_ping=True,
    )
    assert pg_kwargs["pool_size"] == 20
    assert pg_kwargs["max_overflow"] == 30
    assert pg_kwargs["pool_pre_ping"] is True

    sqlite_kwargs = build_engine_kwargs(
        "sqlite+aiosqlite:///./data/maas.db",
        pool_size=20,
        max_overflow=30,
        pool_pre_ping=True,
    )
    assert "pool_size" not in sqlite_kwargs
    assert "max_overflow" not in sqlite_kwargs
    assert "pool_pre_ping" not in sqlite_kwargs


def test_nfr_docker_compose_and_dockerfile_production_standards() -> None:
    """NFR: docker-compose.yml defines postgres/redis/gateway without hardcoded secrets."""
    compose_path = REPO_ROOT / "docker-compose.yml"
    dockerfile_path = REPO_ROOT / "Dockerfile"
    assert compose_path.is_file()
    assert dockerfile_path.is_file()

    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    services = compose["services"]
    assert {"postgres", "redis", "gateway"} <= set(services.keys())
    for svc_name in ("postgres", "redis", "gateway"):
        assert "healthcheck" in services[svc_name]

    gw_env = services["gateway"]["environment"]
    assert "MAAS_ADMIN_MASTER_TOKEN" in gw_env
    assert "${" in str(gw_env["MAAS_ADMIN_MASTER_TOKEN"])
    assert "sk-maas-" not in compose_path.read_text(encoding="utf-8")

    dockerfile_text = dockerfile_path.read_text(encoding="utf-8")
    assert "USER maas" in dockerfile_text
    assert "HEALTHCHECK" in dockerfile_text
    assert "alembic upgrade head" in dockerfile_text
