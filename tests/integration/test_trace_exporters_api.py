"""Integration tests for async OTLP/Langfuse trace export and failure isolation (OBS-05)."""

import asyncio
from pathlib import Path

import httpx
import pytest
import respx
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_HEADERS = {"Authorization": "Bearer test-admin-token"}


async def _run_migrations(db_url: str) -> None:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")


async def _bootstrap(client: httpx.AsyncClient) -> str:
    await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": "exp-model",
            "provider": "openai",
            "upstream_model": "gpt-4o-mini",
            "api_base": "https://exp-upstream.example.com/v1",
            "context_window": 8192,
            "max_output_tokens": 2048,
            "capabilities": {"chat": True, "streaming": True},
            "input_price_per_1m": "1.0",
            "output_price_per_1m": "2.0",
            "deployment_region": "cn-beijing-vpc",
            "deployment_type": "private_gpu",
            "compliance_level": "L1_PUBLIC",
            "quality_tier": 4,
            "baseline_ttft_ms": 300,
        },
    )
    t_resp = await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-exp"})
    tenant_id = t_resp.json()["id"]
    cc_resp = await client.post(
        "/admin/v1/cost-centers",
        headers=ADMIN_HEADERS,
        json={"tenant_id": tenant_id, "name": "cc-exp"},
    )
    k_resp = await client.post(
        "/admin/v1/keys",
        headers=ADMIN_HEADERS,
        json={
            "tenant_id": tenant_id,
            "cost_center_id": cc_resp.json()["id"],
            "allowed_models": ["*"],
        },
    )
    return str(k_resp.json()["api_key"])


@pytest.mark.asyncio
@respx.mock
async def test_obs05_async_export_and_failure_isolation(tmp_path: Path) -> None:
    """OBS-05: OTLP failure does not break chat response, Langfuse export, or DB persistence."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'exporters.db').as_posix()}"
    await _run_migrations(db_url)
    app = create_app(
        Settings(
            database_url=db_url,
            admin_master_token=SecretStr("test-admin-token"),
            models_config="",
            healthcheck_enabled=False,
            obs_otlp_endpoint="https://otel-e2e.example.com",
            obs_langfuse_host="https://langfuse-e2e.example.com",
            obs_langfuse_public_key="pk-e2e",
            obs_langfuse_secret_key=SecretStr("sk-e2e"),
        )
    )
    respx.post("https://exp-upstream.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "chatcmpl-exp",
                "object": "chat.completion",
                "created": 1700000000,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "hello"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 6, "completion_tokens": 4, "total_tokens": 10},
            },
        )
    )
    # OTLP returns 500 error while Langfuse succeeds
    otlp_route = respx.post("https://otel-e2e.example.com/v1/traces").mock(
        return_value=httpx.Response(500, text="collector down")
    )
    langfuse_route = respx.post("https://langfuse-e2e.example.com/api/public/ingestion").mock(
        return_value=httpx.Response(207, json={"successes": [], "errors": []})
    )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        api_key = await _bootstrap(client)
        resp = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "exp-model",
                "messages": [{"role": "user", "content": "hi"}],
            },
        )
        assert resp.status_code == 200
        trace_id = resp.headers["X-Maas-Trace-Id"]

        await asyncio.sleep(0.15)
        assert otlp_route.called
        assert langfuse_route.called

        trace_resp = await client.get(f"/admin/v1/traces/{trace_id}", headers=ADMIN_HEADERS)
        assert trace_resp.status_code == 200
        assert trace_resp.json()["selected_model"] == "exp-model"
