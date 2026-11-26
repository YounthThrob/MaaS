"""Integration tests for SLA weighted scoring and /admin/v1/policies/routing (RTR-03)."""

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, cast

import httpx
import respx
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app
from maas_gateway.modules.router import RouterService

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_TOKEN = "test-admin-token-scoring"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
CHEAP_URL = "http://127.0.0.1:8201/v1/chat/completions"
FLAGSHIP_URL = "http://127.0.0.1:8202/v1/chat/completions"


async def _make_app_client(
    tmp_path: Path,
    *,
    name: str = "scoring.db",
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
        key_hash_salt=SecretStr("scoring-salt"),
        healthcheck_enabled=False,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client


async def _seed_two_models_and_key(client: httpx.AsyncClient) -> dict[str, str]:
    models = [
        {
            "model_id": "cheap-model",
            "provider": "vllm",
            "upstream_model": "cheap-model",
            "api_base": "http://127.0.0.1:8201/v1",
            "context_window": 8192,
            "max_output_tokens": 4096,
            "capabilities": {"chat": True, "streaming": True},
            "quality_tier": 3,
            "baseline_ttft_ms": 200,
            "input_price_per_1m": "0.5",
            "output_price_per_1m": "1.0",
            "deployment_region": "cn-local",
            "deployment_type": "private_gpu",
            "compliance_level": "L3_CONFIDENTIAL",
        },
        {
            "model_id": "flagship-model",
            "provider": "vllm",
            "upstream_model": "flagship-model",
            "api_base": "http://127.0.0.1:8202/v1",
            "context_window": 8192,
            "max_output_tokens": 4096,
            "capabilities": {"chat": True, "streaming": True, "reasoning": True},
            "quality_tier": 5,
            "baseline_ttft_ms": 400,
            "input_price_per_1m": "30.0",
            "output_price_per_1m": "60.0",
            "deployment_region": "cn-local",
            "deployment_type": "private_gpu",
            "compliance_level": "L3_CONFIDENTIAL",
        },
    ]
    for m in models:
        r = await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=m)
        assert r.status_code == 201

    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-score"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-score"},
        )
    ).json()
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": ten["id"],
                "cost_center_id": cc["id"],
                "allowed_models": ["*"],
                "max_compliance_level": "L3_CONFIDENTIAL",
            },
        )
    ).json()
    return {"Authorization": f"Bearer {issued['api_key']}"}


def _ok_body(model: str) -> dict[str, Any]:
    return {
        "id": "chatcmpl-score-1",
        "object": "chat.completion",
        "created": 1730000000,
        "model": model,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
    }


async def test_rtr03_api_sla_routing_selection_200(tmp_path: Path) -> None:
    """RTR-03: low_cost selects cheap-model while high_quality selects flagship-model with score."""
    async for _app, client in _make_app_client(tmp_path, name="sla_select.db"):
        headers = await _seed_two_models_and_key(client)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(CHEAP_URL).mock(
                return_value=httpx.Response(200, json=_ok_body("cheap-model"))
            )
            mock.post(FLAGSHIP_URL).mock(
                return_value=httpx.Response(200, json=_ok_body("flagship-model"))
            )

            r_cost = await client.post(
                "/v1/chat/completions",
                headers={**headers, "X-Maas-SLA": "low_cost"},
                json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            )
            r_qual = await client.post(
                "/v1/chat/completions",
                headers={**headers, "X-Maas-SLA": "high_quality"},
                json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            )

        assert r_cost.status_code == 200
        assert r_cost.headers["X-Maas-Model-Used"] == "cheap-model"
        reason_cost = json.loads(r_cost.headers["X-Maas-Route-Reason"])
        assert reason_cost["sla"] == "low_cost"
        assert isinstance(reason_cost["score"], float)

        assert r_qual.status_code == 200
        assert r_qual.headers["X-Maas-Model-Used"] == "flagship-model"
        reason_qual = json.loads(r_qual.headers["X-Maas-Route-Reason"])
        assert reason_qual["sla"] == "high_quality"
        assert isinstance(reason_qual["score"], float)


async def test_rtr03_api_live_ttft_updates_low_latency_routing(tmp_path: Path) -> None:
    """RTR-03: degraded live TTFT on cheap-model causes low_latency SLA to route to flagship."""
    async for app, client in _make_app_client(tmp_path, name="live_ttft.db"):
        headers = await _seed_two_models_and_key(client)
        router_svc = cast(RouterService, app.state.router_service)
        router_svc.record_ttft("cheap-model", 3500.0)
        router_svc.record_ttft("flagship-model", 250.0)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(FLAGSHIP_URL).mock(
                return_value=httpx.Response(200, json=_ok_body("flagship-model"))
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers={**headers, "X-Maas-SLA": "low_latency"},
                json={"model": "auto", "messages": [{"role": "user", "content": "fast"}]},
            )

        assert resp.status_code == 200
        assert resp.headers["X-Maas-Model-Used"] == "flagship-model"


async def test_rtr03_admin_routing_policy_get_put_200(tmp_path: Path) -> None:
    """PRD §5.2: GET/PUT /admin/v1/policies/routing hot-reloads weights and policy groups."""
    async for _app, client in _make_app_client(tmp_path, name="admin_policy.db"):
        headers = await _seed_two_models_and_key(client)

        r_get = await client.get("/admin/v1/policies/routing", headers=ADMIN_HEADERS)
        assert r_get.status_code == 200
        assert "balanced" in r_get.json()["sla_weights"]

        # Shift balanced weights heavily toward quality so balanced picks flagship-model
        r_put = await client.put(
            "/admin/v1/policies/routing",
            headers=ADMIN_HEADERS,
            json={
                "sla_weights": {
                    "balanced": {"cost": 0.0, "latency": 0.0, "quality": 1.0},
                },
                "policy_groups": {
                    "smart-chat": {"sla": "balanced", "compliance": "L3_CONFIDENTIAL"},
                },
            },
        )
        assert r_put.status_code == 200
        assert r_put.json()["sla_weights"]["balanced"]["quality"] == 1.0

        with respx.mock(assert_all_called=True) as mock:
            mock.post(FLAGSHIP_URL).mock(
                return_value=httpx.Response(200, json=_ok_body("flagship-model"))
            )
            r_chat = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "smart-chat", "messages": [{"role": "user", "content": "hi"}]},
            )
        assert r_chat.status_code == 200
        assert r_chat.headers["X-Maas-Model-Used"] == "flagship-model"


async def test_rtr03_admin_routing_policy_invalid_weights_400(tmp_path: Path) -> None:
    """PRD §5.2: negative or all-zero SLA weights return HTTP 400 and leave policy unchanged."""
    async for _app, client in _make_app_client(tmp_path, name="invalid_policy.db"):
        r_zero = await client.put(
            "/admin/v1/policies/routing",
            headers=ADMIN_HEADERS,
            json={
                "sla_weights": {"balanced": {"cost": 0.0, "latency": 0.0, "quality": 0.0}},
            },
        )
        assert r_zero.status_code == 400
        assert r_zero.json()["error"]["type"] == "invalid_request_error"

        r_neg = await client.put(
            "/admin/v1/policies/routing",
            headers=ADMIN_HEADERS,
            json={
                "sla_weights": {"balanced": {"cost": -0.2, "latency": 0.5, "quality": 0.5}},
            },
        )
        assert r_neg.status_code == 400
