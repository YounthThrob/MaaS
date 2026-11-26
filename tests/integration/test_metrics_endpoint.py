"""Integration tests for GET /metrics Prometheus exposition endpoint (OBS-04, PRD §5.1)."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import respx
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_TOKEN = "test-admin-token-metrics"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
UPSTREAM_URL = "http://127.0.0.1:8901/v1/chat/completions"


async def _make_client(
    tmp_path: Path,
    *,
    name: str = "metrics.db",
) -> AsyncIterator[httpx.AsyncClient]:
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
        key_hash_salt=SecretStr("metrics-salt"),
        healthcheck_enabled=False,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


async def _seed_model_and_key(client: httpx.AsyncClient) -> dict[str, str]:
    r_m = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": "metrics-model",
            "provider": "vllm",
            "upstream_model": "metrics-model",
            "api_base": "http://127.0.0.1:8901/v1",
            "context_window": 8192,
            "max_output_tokens": 4096,
            "capabilities": {"chat": True, "streaming": True},
            "quality_tier": 4,
            "baseline_ttft_ms": 200,
            "deployment_region": "cn-local",
            "deployment_type": "private_gpu",
            "compliance_level": "L3_CONFIDENTIAL",
        },
    )
    assert r_m.status_code == 201

    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-met"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-met"},
        )
    ).json()
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": ten["id"],
                "cost_center_id": cc["id"],
                "allowed_models": ["metrics-model"],
                "max_compliance_level": "L3_CONFIDENTIAL",
            },
        )
    ).json()
    return {"Authorization": f"Bearer {issued['api_key']}"}


def _ok_body() -> dict[str, Any]:
    return {
        "id": "chatcmpl-met-1",
        "object": "chat.completion",
        "created": 1730000000,
        "model": "metrics-model",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
    }


async def test_obs04_metrics_increments_on_chat_and_stream_200(tmp_path: Path) -> None:
    """OBS-04: GET /metrics exposes incremented request, TTFT/TPOT, and token metrics."""
    async for client in _make_client(tmp_path, name="met_ok.db"):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
            r_chat = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "metrics-model", "messages": [{"role": "user", "content": "hi"}]},
            )
        assert r_chat.status_code == 200

        r_met = await client.get("/metrics")
        assert r_met.status_code == 200
        text = r_met.text
        assert "maas_requests_total{" in text
        assert 'model="metrics-model"' in text
        assert 'maas_ttft_seconds_count{model="metrics-model"} 1.0' in text
        assert 'maas_tpot_seconds_count{model="metrics-model"} 1.0' in text
        assert 'type="prompt"} 20.0' in text
        assert 'type="completion"} 10.0' in text


async def test_obs04_metrics_records_upstream_errors(tmp_path: Path) -> None:
    """OBS-04: upstream timeout increments maas_upstream_errors_total."""
    async for client in _make_client(tmp_path, name="met_err.db"):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(side_effect=httpx.ReadTimeout("timed out"))
            r_chat = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "metrics-model", "messages": [{"role": "user", "content": "hi"}]},
            )
        assert r_chat.status_code == 504

        r_met = await client.get("/metrics")
        assert r_met.status_code == 200
        assert (
            'maas_upstream_errors_total{error_type="upstream_timeout",model="metrics-model"} 1.0'
            in r_met.text
        )
