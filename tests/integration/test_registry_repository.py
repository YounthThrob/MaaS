"""Integration tests for model_registry Alembic migration and RegistryRepository."""

import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config

from maas_gateway.core.db import create_engine_and_sessionmaker
from maas_gateway.modules.registry.repository import RegistryRepository
from maas_gateway.modules.registry.schemas import (
    ComplianceLevel,
    DeploymentType,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
)


class _MutableClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


def _alembic_config(db_url: str) -> Config:
    repo_root = Path(__file__).resolve().parents[2]
    cfg = Config(str(repo_root / "alembic.ini"))
    cfg.set_main_option("script_location", str(repo_root / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


def _make_record(
    model_id: str,
    *,
    baseline_ttft_ms: int = 350,
    input_price: str = "0.12345678",
    output_price: str = "2.50",
) -> ModelRecord:
    return ModelRecord(
        model_id=model_id,
        provider=ProviderType.VLLM,
        upstream_model="Qwen2.5-14B-Instruct-AWQ",
        api_base="http://127.0.0.1:8000/v1",
        api_key_ref=None,
        context_window=8192,
        max_output_tokens=4096,
        capabilities=ModelCapabilities(tool_calling=True, json_schema=True),
        quality_tier=4,
        baseline_ttft_ms=baseline_ttft_ms,
        input_price_per_1m=Decimal(input_price),
        output_price_per_1m=Decimal(output_price),
        deployment_region="cn-xinjiang-private",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
    )


def test_alembic_upgrade_and_downgrade_model_registry(tmp_path: Path) -> None:
    """Verify Alembic migration creates and cleanly rolls back model_registry on SQLite."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'mig.db').as_posix()}"
    cfg = _alembic_config(db_url)
    command.upgrade(cfg, "head")
    command.downgrade(cfg, "-1")
    command.upgrade(cfg, "head")


async def test_reg03_and_reg06_repository_decimal_roundtrip_and_idempotent_upsert(
    tmp_path: Path,
) -> None:
    """REG-03/REG-06: Preserve 8-decimal precision, created_at, and unlisted rows on upsert."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'repo.db').as_posix()}"
    await asyncio.to_thread(command.upgrade, _alembic_config(db_url), "head")

    t0 = datetime(2026, 11, 25, 10, 0, 0, tzinfo=timezone.utc)
    clock = _MutableClock(t0)
    engine, session_factory = create_engine_and_sessionmaker(db_url)
    try:
        repo = RegistryRepository(session_factory, clock)
        await repo.upsert_many(
            [
                _make_record("qwen-14b-private", baseline_ttft_ms=350),
                _make_record("custom-dynamic-model", baseline_ttft_ms=500),
            ]
        )

        initial = await repo.get_by_id("qwen-14b-private")
        assert initial is not None
        assert initial.input_price_per_1m == Decimal("0.12345678")
        assert initial.output_price_per_1m == Decimal("2.50")
        assert initial.currency == "CNY"
        assert initial.created_at == t0
        assert initial.updated_at == t0

        t1 = t0 + timedelta(minutes=5)
        clock.current = t1
        await repo.upsert_many([_make_record("qwen-14b-private", baseline_ttft_ms=280)])

        updated = await repo.get_by_id("qwen-14b-private")
        assert updated is not None
        assert updated.baseline_ttft_ms == 280
        assert updated.created_at == t0
        assert updated.updated_at == t1

        all_models = await repo.list_all()
        assert [m.model_id for m in all_models] == ["custom-dynamic-model", "qwen-14b-private"]
    finally:
        await engine.dispose()


async def test_reg06_repository_crud_and_cursor_pagination(tmp_path: Path) -> None:
    """REG-06: Repository create/update/delete and keyset cursor pagination work cleanly."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'repo_crud.db').as_posix()}"
    await asyncio.to_thread(command.upgrade, _alembic_config(db_url), "head")

    t0 = datetime(2026, 11, 25, 11, 0, 0, tzinfo=timezone.utc)
    clock = _MutableClock(t0)
    engine, session_factory = create_engine_and_sessionmaker(db_url)
    try:
        repo = RegistryRepository(session_factory, clock)
        for mid in ("model-c", "model-a", "model-b"):
            await repo.create(_make_record(mid))

        page1, has_more1 = await repo.list_paginated(limit=2)
        assert [m.model_id for m in page1] == ["model-a", "model-b"]
        assert has_more1 is True

        page2, has_more2 = await repo.list_paginated(limit=2, after_model_id=page1[-1].model_id)
        assert [m.model_id for m in page2] == ["model-c"]
        assert has_more2 is False

        clock.current = t0 + timedelta(minutes=1)
        updated = await repo.update("model-a", _make_record("model-a", baseline_ttft_ms=190))
        assert updated is not None
        assert updated.baseline_ttft_ms == 190
        assert updated.created_at == t0

        assert await repo.delete("model-b") is True
        assert await repo.delete("model-b") is False
        assert await repo.get_by_id("model-b") is None
    finally:
        await engine.dispose()
