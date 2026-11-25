"""Integration tests for zero-restart hot reload and rollback snapshot safety (REG-06)."""

import asyncio
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from maas_gateway.core.clock import SystemClock
from maas_gateway.core.db import create_engine_and_sessionmaker
from maas_gateway.core.errors import InvalidRequestError
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCreateRequest,
    ModelUpdateRequest,
    ProviderType,
    RegistryService,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


async def _upgrade_db(db_url: str) -> None:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")


def _sample_create(model_id: str = "qwen-14b-private") -> ModelCreateRequest:
    return ModelCreateRequest(
        model_id=model_id,
        provider=ProviderType.VLLM,
        upstream_model="Qwen2.5-14B-Instruct-AWQ",
        api_base="http://127.0.0.1:8000/v1",
        api_key_ref="VLLM_LOCAL_API_KEY",
        context_window=8192,
        max_output_tokens=4096,
        quality_tier=4,
        baseline_ttft_ms=350,
        input_price_per_1m=Decimal("0"),
        output_price_per_1m=Decimal("0"),
        deployment_region="cn-xinjiang-private",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
    )


async def test_reg06_hot_reload_snapshot_after_crud(tmp_path: Path) -> None:
    """REG-06: Create, update, and delete immediately reflect in snapshot without restart."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'hot_reload.db').as_posix()}"
    await _upgrade_db(db_url)
    engine, session_factory = create_engine_and_sessionmaker(db_url)
    try:
        service = RegistryService(session_factory, SystemClock())
        await service.refresh_snapshot()
        assert service.get_model("qwen-14b-private") is None

        await service.create_model(_sample_create())
        created = service.get_model("qwen-14b-private")
        assert created is not None
        assert created.health_status is HealthStatus.ACTIVE
        assert len(service.list_models()) == 1

        await service.update_model(
            "qwen-14b-private",
            ModelUpdateRequest(health_status=HealthStatus.DISABLED),
        )
        updated = service.get_model("qwen-14b-private")
        assert updated is not None
        assert updated.health_status is HealthStatus.DISABLED

        await service.delete_model("qwen-14b-private")
        assert service.get_model("qwen-14b-private") is None
        assert service.list_models() == ()
    finally:
        await engine.dispose()


async def test_reg06_failed_write_preserves_active_snapshot(tmp_path: Path) -> None:
    """REG-06: Validation failure on update leaves both DB and active snapshot untouched."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'rollback.db').as_posix()}"
    await _upgrade_db(db_url)
    engine, session_factory = create_engine_and_sessionmaker(db_url)
    try:
        service = RegistryService(session_factory, SystemClock())
        await service.create_model(_sample_create())

        # Cross-field violation: L3_CONFIDENTIAL cannot be changed to public_api
        with pytest.raises(InvalidRequestError):
            await service.update_model(
                "qwen-14b-private",
                ModelUpdateRequest(deployment_type=DeploymentType.PUBLIC_API),
            )

        snap = service.get_model("qwen-14b-private")
        assert snap is not None
        assert snap.deployment_type is DeploymentType.PRIVATE_GPU
        assert snap.health_status is HealthStatus.ACTIVE

        persisted = await service.get_model_detail("qwen-14b-private")
        assert persisted.deployment_type is DeploymentType.PRIVATE_GPU
    finally:
        await engine.dispose()
