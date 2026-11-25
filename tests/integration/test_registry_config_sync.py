"""Integration tests for REG-06 startup config sync and in-memory read-only snapshot."""

import asyncio
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from pydantic import ValidationError
from sqlalchemy import event

from maas_gateway.core.clock import SystemClock
from maas_gateway.core.config import Settings
from maas_gateway.core.db import create_engine_and_sessionmaker
from maas_gateway.main import create_app
from maas_gateway.modules.registry import (
    ComplianceLevel,
    DeploymentType,
    ModelCapabilities,
    ModelRecord,
    ProviderType,
    RegistryConfigError,
    RegistryService,
)
from maas_gateway.modules.registry.repository import RegistryRepository

REPO_ROOT = Path(__file__).resolve().parents[2]


async def _upgrade_db(db_url: str) -> None:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")


def _write_two_models_yaml(
    path: Path,
    *,
    qwen_ttft: int = 350,
    qwen_quality: int = 4,
) -> Path:
    path.write_text(
        f"""
models:
  - model_id: qwen-14b-private
    provider: vllm
    upstream_model: Qwen2.5-14B-Instruct-AWQ
    api_base: http://127.0.0.1:8000/v1
    api_key_ref: VLLM_LOCAL_API_KEY
    context_window: 8192
    max_output_tokens: 4096
    capabilities:
      chat: true
      streaming: true
      tool_calling: true
      json_schema: true
      vision: false
      reasoning: false
    quality_tier: {qwen_quality}
    baseline_ttft_ms: {qwen_ttft}
    input_price_per_1m: "0.00000000"
    output_price_per_1m: "0.00000000"
    currency: CNY
    deployment_region: cn-xinjiang-private
    deployment_type: private_gpu
    compliance_level: L3_CONFIDENTIAL
  - model_id: deepseek-chat
    provider: deepseek
    upstream_model: deepseek-chat
    api_base: https://api.deepseek.com/v1
    api_key_ref: DEEPSEEK_API_KEY
    context_window: 65536
    max_output_tokens: 8192
    capabilities:
      chat: true
      streaming: true
      tool_calling: true
      json_schema: true
      vision: false
      reasoning: false
    quality_tier: 5
    baseline_ttft_ms: 600
    input_price_per_1m: "1.12345678"
    output_price_per_1m: "2.50"
    deployment_region: global-cloud
    deployment_type: public_api
    compliance_level: L1_PUBLIC
""",
        encoding="utf-8",
    )
    return path


async def test_reg06_initial_startup_sync_from_yaml(tmp_path: Path) -> None:
    """REG-06: First startup syncs models from YAML into DB and mounts RegistryService snapshot."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'init.db').as_posix()}"
    await _upgrade_db(db_url)
    cfg_file = _write_two_models_yaml(tmp_path / "models.yaml")

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        database_url=db_url,
        models_config=str(cfg_file),
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        registry: RegistryService = app.state.registry_service
        models = registry.list_models()
        assert len(models) == 2
        qwen = registry.get_model("qwen-14b-private")
        deepseek = registry.get_model("deepseek-chat")
        assert qwen is not None
        assert qwen.compliance_level is ComplianceLevel.L3_CONFIDENTIAL
        assert deepseek is not None
        assert deepseek.input_price_per_1m == Decimal("1.12345678")
        assert deepseek.currency == "CNY"


async def test_reg06_idempotent_upsert_preserves_non_yaml_models(tmp_path: Path) -> None:
    """REG-06: Restarting with updated YAML updates declared models and keeps unlisted DB models."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'upsert.db').as_posix()}"
    await _upgrade_db(db_url)
    cfg_file = _write_two_models_yaml(tmp_path / "models.yaml", qwen_ttft=350)

    # Pre-seed a dynamic model not listed in YAML
    engine, session_factory = create_engine_and_sessionmaker(db_url)
    try:
        repo = RegistryRepository(session_factory, SystemClock())
        await repo.upsert_many(
            [
                ModelRecord(
                    model_id="custom-model",
                    provider=ProviderType.OPENAI_COMPATIBLE,
                    upstream_model="custom-v1",
                    api_base="http://127.0.0.1:9000/v1",
                    context_window=4096,
                    max_output_tokens=1024,
                    capabilities=ModelCapabilities(),
                    quality_tier=3,
                    baseline_ttft_ms=400,
                    deployment_region="cn-local",
                    deployment_type=DeploymentType.PRIVATE_GPU,
                    compliance_level=ComplianceLevel.L2_INTERNAL,
                )
            ]
        )
    finally:
        await engine.dispose()

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        database_url=db_url,
        models_config=str(cfg_file),
    )
    app1 = create_app(settings=settings)
    async with app1.router.lifespan_context(app1):
        assert app1.state.registry_service.get_model("qwen-14b-private").baseline_ttft_ms == 350

    # Modify YAML and restart
    _write_two_models_yaml(cfg_file, qwen_ttft=220)
    app2 = create_app(settings=settings)
    async with app2.router.lifespan_context(app2):
        registry: RegistryService = app2.state.registry_service
        ids = [m.model_id for m in registry.list_models()]
        assert ids == ["custom-model", "deepseek-chat", "qwen-14b-private"]
        qwen = registry.get_model("qwen-14b-private")
        assert qwen is not None
        assert qwen.baseline_ttft_ms == 220


@pytest.mark.parametrize(
    "bad_content",
    [
        "models: [broken_yaml",
        """
models:
  - model_id: dup-model
    provider: vllm
    upstream_model: m1
    api_base: http://127.0.0.1:8000/v1
    context_window: 4096
    max_output_tokens: 1024
    quality_tier: 3
    baseline_ttft_ms: 200
    deployment_region: cn-local
    deployment_type: private_gpu
    compliance_level: L2_INTERNAL
  - model_id: dup-model
    provider: vllm
    upstream_model: m2
    api_base: http://127.0.0.1:8001/v1
    context_window: 4096
    max_output_tokens: 1024
    quality_tier: 3
    baseline_ttft_ms: 200
    deployment_region: cn-local
    deployment_type: private_gpu
    compliance_level: L2_INTERNAL
""",
    ],
)
async def test_reg06_fails_fast_on_malformed_yaml_or_duplicate_model_id(
    tmp_path: Path,
    bad_content: str,
) -> None:
    """REG-06: Malformed YAML or duplicate model_id fails startup fast with zero partial writes."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'failfast.db').as_posix()}"
    await _upgrade_db(db_url)
    bad_file = tmp_path / "bad_models.yaml"
    bad_file.write_text(bad_content, encoding="utf-8")

    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        database_url=db_url,
        models_config=str(bad_file),
    )
    app = create_app(settings=settings)
    with pytest.raises(RegistryConfigError):
        async with app.router.lifespan_context(app):
            pass

    engine, session_factory = create_engine_and_sessionmaker(db_url)
    try:
        repo = RegistryRepository(session_factory, SystemClock())
        assert await repo.list_all() == []
    finally:
        await engine.dispose()


async def test_reg06_empty_config_path_skips_file_sync(tmp_path: Path) -> None:
    """REG-06: Empty MAAS_MODELS_CONFIG skips file sync and loads existing DB records."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'empty_cfg.db').as_posix()}"
    await _upgrade_db(db_url)
    cfg_file = _write_two_models_yaml(tmp_path / "models.yaml")

    # Seed DB first
    seed_app = create_app(
        settings=Settings(
            _env_file=None,  # type: ignore[call-arg]
            env="test",
            database_url=db_url,
            models_config=str(cfg_file),
        )
    )
    async with seed_app.router.lifespan_context(seed_app):
        assert len(seed_app.state.registry_service.list_models()) == 2

    # Start with empty models_config
    app = create_app(
        settings=Settings(
            _env_file=None,  # type: ignore[call-arg]
            env="test",
            database_url=db_url,
            models_config="",
        )
    )
    async with app.router.lifespan_context(app):
        registry: RegistryService = app.state.registry_service
        assert [m.model_id for m in registry.list_models()] == [
            "deepseek-chat",
            "qwen-14b-private",
        ]


async def test_reg06_snapshot_reads_without_db_queries(tmp_path: Path) -> None:
    """REG-06: Hot-path get_model/list_models read from memory with zero SQL queries."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'snapshot.db').as_posix()}"
    await _upgrade_db(db_url)
    cfg_file = _write_two_models_yaml(tmp_path / "models.yaml")

    app = create_app(
        settings=Settings(
            _env_file=None,  # type: ignore[call-arg]
            env="test",
            database_url=db_url,
            models_config=str(cfg_file),
        )
    )
    async with app.router.lifespan_context(app):
        sql_count = 0

        def _count_queries(*_args: Any) -> None:  # Any: SQLAlchemy event hook signature
            nonlocal sql_count
            sql_count += 1

        event.listen(app.state.db_engine.sync_engine, "before_cursor_execute", _count_queries)
        try:
            registry: RegistryService = app.state.registry_service
            model = registry.get_model("qwen-14b-private")
            models = registry.list_models()
            assert model is not None
            assert len(models) == 2
            assert isinstance(models, tuple)
            with pytest.raises(ValidationError):
                model.quality_tier = 1  # type: ignore[misc]
            assert sql_count == 0
        finally:
            event.remove(app.state.db_engine.sync_engine, "before_cursor_execute", _count_queries)


async def test_reg06_snapshot_refreshes_after_update(tmp_path: Path) -> None:
    """REG-06: Updating config and re-syncing immediately refreshes the in-memory snapshot."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'refresh.db').as_posix()}"
    await _upgrade_db(db_url)
    cfg_file = _write_two_models_yaml(tmp_path / "models.yaml", qwen_quality=4)

    app = create_app(
        settings=Settings(
            _env_file=None,  # type: ignore[call-arg]
            env="test",
            database_url=db_url,
            models_config=str(cfg_file),
        )
    )
    async with app.router.lifespan_context(app):
        registry: RegistryService = app.state.registry_service
        before = registry.get_model("qwen-14b-private")
        assert before is not None and before.quality_tier == 4

        _write_two_models_yaml(cfg_file, qwen_quality=5)
        await registry.sync_from_config(cfg_file)

        after = registry.get_model("qwen-14b-private")
        assert after is not None and after.quality_tier == 5
