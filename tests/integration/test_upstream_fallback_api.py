"""End-to-end integration tests for automatic upstream fallback (RTR-03)."""

import asyncio
import json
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
ADMIN_TOKEN = "test-admin-token-fallback"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
MODEL_A_URL = "http://127.0.0.1:8401/v1/chat/completions"
MODEL_B_URL = "http://127.0.0.1:8402/v1/chat/completions"


async def _make_client(
    tmp_path: Path,
    *,
    name: str = "fallback.db",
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
        key_hash_salt=SecretStr("fallback-salt"),
        healthcheck_enabled=False,
        router_max_fallback_retries=2,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


async def _seed_two_private_models_and_key(client: httpx.AsyncClient) -> dict[str, str]:
    for mid, port, tier in (("model-a", 8401, 5), ("model-b", 8402, 4)):
        r = await client.post(
            "/admin/v1/models",
            headers=ADMIN_HEADERS,
            json={
                "model_id": mid,
                "provider": "vllm",
                "upstream_model": mid,
                "api_base": f"http://127.0.0.1:{port}/v1",
                "context_window": 8192,
                "max_output_tokens": 4096,
                "capabilities": {"chat": True, "streaming": True},
                "quality_tier": tier,
                "baseline_ttft_ms": 200,
                "deployment_region": "cn-local",
                "deployment_type": "private_gpu",
                "compliance_level": "L3_CONFIDENTIAL",
            },
        )
        assert r.status_code == 201

    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-fb"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-fb"},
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
        "id": "chatcmpl-fb-api",
        "object": "chat.completion",
        "created": 1730000000,
        "model": model,
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 6, "completion_tokens": 2, "total_tokens": 8},
    }


async def test_rtr03_api_timeout_triggers_fallback_200(tmp_path: Path) -> None:
    """RTR-03: timeout on model-a automatically falls back to model-b and sets headers."""
    async for client in _make_client(tmp_path, name="fb_timeout.db"):
        headers = await _seed_two_private_models_and_key(client)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(MODEL_A_URL).mock(side_effect=httpx.ReadTimeout("timed out"))
            mock.post(MODEL_B_URL).mock(return_value=httpx.Response(200, json=_ok_body("model-b")))
            resp = await client.post(
                "/v1/chat/completions",
                headers={**headers, "X-Maas-Compliance": "L3_CONFIDENTIAL"},
                json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            )

        assert resp.status_code == 200
        assert resp.headers["X-Maas-Model-Used"] == "model-b"
        assert resp.headers["X-Maas-Fallback-Used"] == "true"
        reason = json.loads(resp.headers["X-Maas-Route-Reason"])
        assert reason["selected"] == "model-b"
        assert reason["fallback_chain"] == ["model-a", "model-b"]


async def test_rtr03_api_upstream_400_does_not_fallback(tmp_path: Path) -> None:
    """RTR-03: HTTP 400 from model-a returns 400 immediately without calling model-b."""
    async for client in _make_client(tmp_path, name="fb_400.db"):
        headers = await _seed_two_private_models_and_key(client)

        with respx.mock(assert_all_called=False) as mock:
            mock.post(MODEL_A_URL).mock(
                return_value=httpx.Response(400, json={"error": {"message": "invalid param"}})
            )
            route_b = mock.post(MODEL_B_URL).mock(
                return_value=httpx.Response(200, json=_ok_body("model-b"))
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            )

        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "upstream_bad_request"
        assert route_b.call_count == 0


async def test_rtr03_api_all_candidates_failed_returns_502_or_504(tmp_path: Path) -> None:
    """RTR-03: when all candidates fail, returns last upstream error (502/504)."""
    async for client in _make_client(tmp_path, name="fb_all_fail.db"):
        headers = await _seed_two_private_models_and_key(client)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(MODEL_A_URL).mock(return_value=httpx.Response(503))
            mock.post(MODEL_B_URL).mock(side_effect=httpx.ReadTimeout("timed out"))
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
            )

        assert resp.status_code == 504
        assert resp.json()["error"]["code"] == "upstream_timeout"


async def test_rtr03_api_streaming_connect_error_fallbacks_200(tmp_path: Path) -> None:
    """RTR-03: SSE streaming falls back to model-b when model-a returns 503 during connect."""
    async for client in _make_client(tmp_path, name="fb_stream.db"):
        headers = await _seed_two_private_models_and_key(client)
        sse_body = (
            'data: {"id":"cmpl-1","object":"chat.completion.chunk","created":1730000000,'
            '"model":"model-b","choices":[{"index":0,"delta":{"content":"Recovered"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        with respx.mock(assert_all_called=True) as mock:
            mock.post(MODEL_A_URL).mock(return_value=httpx.Response(503))
            mock.post(MODEL_B_URL).mock(
                return_value=httpx.Response(
                    200,
                    content=sse_body.encode("utf-8"),
                    headers={"Content-Type": "text/event-stream"},
                )
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "auto",
                    "stream": True,
                    "messages": [{"role": "user", "content": "stream"}],
                },
            )

        assert resp.status_code == 200
        assert resp.headers["X-Maas-Model-Used"] == "model-b"
        assert resp.headers["X-Maas-Fallback-Used"] == "true"
        assert "Recovered" in resp.text
