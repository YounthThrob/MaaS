"""Integration tests for periodic model health probing, circuit breaking, and recovery (REG-05)."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import cast

import httpx
import respx
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app
from maas_gateway.modules.registry import (
    HealthStatus,
    ModelHealthChecker,
    ModelRecord,
    ModelUpdateRequest,
    ProbeOutcome,
    RegistryService,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_TOKEN = "test-admin-token-healthcheck"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


async def _make_app(
    tmp_path: Path,
    *,
    name: str = "health.db",
    healthcheck_enabled: bool = False,
    interval_seconds: float = 30.0,
    failure_threshold: int = 3,
    recovery_threshold: int = 1,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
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
        key_hash_salt=SecretStr("health-salt"),
        healthcheck_enabled=healthcheck_enabled,
        healthcheck_interval_seconds=interval_seconds,
        healthcheck_timeout_seconds=1.0,
        healthcheck_failure_threshold=failure_threshold,
        healthcheck_recovery_threshold=recovery_threshold,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client


async def _register_model(
    client: httpx.AsyncClient,
    *,
    model_id: str,
    api_base: str,
    health_status: str = "active",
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


async def test_reg05_consecutive_timeouts_trip_circuit_to_degraded(tmp_path: Path) -> None:
    """REG-05: 3 consecutive timeouts trip an active model to degraded in DB and snapshot."""
    async for app, client in _make_app(tmp_path, name="trip.db", failure_threshold=3):
        await _register_model(
            client,
            model_id="qwen-14b-private",
            api_base="http://127.0.0.1:8001/v1",
        )
        checker = cast(ModelHealthChecker, app.state.health_checker)
        registry = cast(RegistryService, app.state.registry_service)

        with respx.mock(assert_all_called=True) as mock:
            mock.get("http://127.0.0.1:8001/v1/models").mock(
                side_effect=httpx.ReadTimeout("timed out")
            )
            r1 = await checker.run_once()
            assert r1[0].health_status is HealthStatus.ACTIVE
            assert r1[0].error == "timeout"

            r2 = await checker.run_once()
            assert r2[0].health_status is HealthStatus.ACTIVE

            r3 = await checker.run_once()
            assert r3[0].previous_status is HealthStatus.ACTIVE
            assert r3[0].health_status is HealthStatus.DEGRADED

        snap = registry.get_model("qwen-14b-private")
        assert snap is not None and snap.health_status is HealthStatus.DEGRADED
        detail = await registry.get_model_detail("qwen-14b-private")
        assert detail.health_status is HealthStatus.DEGRADED


async def test_reg05_degraded_model_recovers_to_active_on_success(tmp_path: Path) -> None:
    """REG-05: degraded model automatically recovers to active on successful probe."""
    async for app, client in _make_app(tmp_path, name="recover.db", recovery_threshold=1):
        await _register_model(
            client,
            model_id="qwen-14b-private",
            api_base="http://127.0.0.1:8002/v1",
            health_status="degraded",
        )
        checker = cast(ModelHealthChecker, app.state.health_checker)
        registry = cast(RegistryService, app.state.registry_service)

        with respx.mock(assert_all_called=True) as mock:
            mock.get("http://127.0.0.1:8002/v1/models").mock(
                return_value=httpx.Response(200, json={"object": "list", "data": []})
            )
            results = await checker.run_once()

        assert len(results) == 1
        assert results[0].healthy is True
        assert results[0].previous_status is HealthStatus.DEGRADED
        assert results[0].health_status is HealthStatus.ACTIVE

        snap = registry.get_model("qwen-14b-private")
        assert snap is not None and snap.health_status is HealthStatus.ACTIVE
        detail = await registry.get_model_detail("qwen-14b-private")
        assert detail.health_status is HealthStatus.ACTIVE


async def test_reg05_single_model_probe_error_does_not_block_others(tmp_path: Path) -> None:
    """REG-05: connection error on broken-model does not block healthy-model in same round."""
    async for app, client in _make_app(tmp_path, name="isolate.db", failure_threshold=3):
        await _register_model(
            client,
            model_id="broken-model",
            api_base="http://127.0.0.1:8003/v1",
        )
        await _register_model(
            client,
            model_id="qwen-14b-private",
            api_base="http://127.0.0.1:8004/v1",
        )
        checker = cast(ModelHealthChecker, app.state.health_checker)

        with respx.mock(assert_all_called=True) as mock:
            mock.get("http://127.0.0.1:8003/v1/models").mock(
                side_effect=httpx.ConnectError("connection refused")
            )
            mock.get("http://127.0.0.1:8004/v1/models").mock(
                return_value=httpx.Response(200, json={"object": "list", "data": []})
            )
            results = await checker.run_once()

        by_id = {r.model_id: r for r in results}
        assert by_id["broken-model"].healthy is False
        assert by_id["broken-model"].error == "connection_error"
        assert by_id["qwen-14b-private"].healthy is True
        assert by_id["qwen-14b-private"].health_status is HealthStatus.ACTIVE


async def test_reg05_periodic_probe_skips_disabled_model(tmp_path: Path) -> None:
    """REG-05: periodic run_once skips disabled models without sending upstream probes."""
    async for app, client in _make_app(tmp_path, name="skip_disabled.db"):
        await _register_model(
            client,
            model_id="qwen-14b-private",
            api_base="http://127.0.0.1:8005/v1",
            health_status="disabled",
        )
        checker = cast(ModelHealthChecker, app.state.health_checker)
        registry = cast(RegistryService, app.state.registry_service)

        with respx.mock(assert_all_called=False) as mock:
            route = mock.get("http://127.0.0.1:8005/v1/models").mock(
                return_value=httpx.Response(200)
            )
            results = await checker.run_once()

        assert results == []
        assert route.call_count == 0
        snap = registry.get_model("qwen-14b-private")
        assert snap is not None and snap.health_status is HealthStatus.DISABLED


async def test_reg05_in_flight_probe_does_not_overwrite_disabled_or_deleted_model(
    tmp_path: Path,
) -> None:
    """REG-05: in-flight failing probe does not overwrite admin disabled or deleted state."""
    async for app, client in _make_app(tmp_path, name="inflight.db", failure_threshold=1):
        await _register_model(
            client,
            model_id="model-to-disable",
            api_base="http://127.0.0.1:8006/v1",
        )
        await _register_model(
            client,
            model_id="model-to-delete",
            api_base="http://127.0.0.1:8007/v1",
        )
        registry = cast(RegistryService, app.state.registry_service)
        clock = app.state.clock

        started_disable = asyncio.Event()
        release_disable = asyncio.Event()
        started_delete = asyncio.Event()
        release_delete = asyncio.Event()

        class _CoordinatedFailingProber:
            def __init__(
                self,
                on_disable: asyncio.Event,
                wait_disable: asyncio.Event,
                on_delete: asyncio.Event,
                wait_delete: asyncio.Event,
            ) -> None:
                self._on_disable = on_disable
                self._wait_disable = wait_disable
                self._on_delete = on_delete
                self._wait_delete = wait_delete

            async def probe(self, model: ModelRecord) -> ProbeOutcome:
                if model.model_id == "model-to-disable":
                    self._on_disable.set()
                    await self._wait_disable.wait()
                elif model.model_id == "model-to-delete":
                    self._on_delete.set()
                    await self._wait_delete.wait()
                return ProbeOutcome(healthy=False, latency_ms=10, error="timeout")

        checker = ModelHealthChecker(
            registry,
            _CoordinatedFailingProber(
                started_disable,
                release_disable,
                started_delete,
                release_delete,
            ),
            clock,
            failure_threshold=1,
            recovery_threshold=1,
        )

        task = asyncio.create_task(checker.run_once())
        await asyncio.wait_for(started_disable.wait(), timeout=2.0)
        await asyncio.wait_for(started_delete.wait(), timeout=2.0)

        await registry.update_model(
            "model-to-disable",
            ModelUpdateRequest(health_status=HealthStatus.DISABLED),
        )
        await registry.delete_model("model-to-delete")

        release_disable.set()
        release_delete.set()
        await task

        disabled_snap = registry.get_model("model-to-disable")
        assert disabled_snap is not None
        assert disabled_snap.health_status is HealthStatus.DISABLED
        assert (await registry.get_model_detail("model-to-disable")).health_status is (
            HealthStatus.DISABLED
        )

        assert registry.get_model("model-to-delete") is None


async def test_reg05_lifespan_starts_and_stops_background_healthcheck_cleanly(
    tmp_path: Path,
) -> None:
    """REG-05: lifespan starts background task when enabled and cancels it cleanly on exit."""
    async for app, _client in _make_app(
        tmp_path,
        name="lifespan_bg.db",
        healthcheck_enabled=True,
        interval_seconds=60.0,
    ):
        checker = cast(ModelHealthChecker, app.state.health_checker)
        assert checker._task is not None
        assert not checker._task.done()
    assert checker._task is None
