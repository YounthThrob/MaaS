"""Integration tests for request_traces recording and /admin/v1/traces + /stats/overview."""

import asyncio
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
from maas_gateway.modules.observability import ObservabilityService

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_TOKEN = "test-admin-token-traces"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
UPSTREAM_URL = "http://127.0.0.1:8801/v1/chat/completions"


async def _make_app_client(
    tmp_path: Path,
    *,
    name: str = "traces.db",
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
        key_hash_salt=SecretStr("traces-salt"),
        healthcheck_enabled=False,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client


async def _seed_model_and_key(client: httpx.AsyncClient) -> dict[str, str]:
    r_m = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": "trace-model",
            "provider": "vllm",
            "upstream_model": "trace-model",
            "api_base": "http://127.0.0.1:8801/v1",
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
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-obs"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-obs"},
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


def _ok_body() -> dict[str, Any]:
    return {
        "id": "chatcmpl-obs-1",
        "object": "chat.completion",
        "created": 1730000000,
        "model": "trace-model",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


async def test_obs02_streaming_records_ttft_tpot_and_trace_detail_200(tmp_path: Path) -> None:
    """OBS-02/03: streaming request persists ttft_ms, tpot_ms, route_reason, and tokens."""
    async for app, client in _make_app_client(tmp_path, name="stream_trace.db"):
        headers = await _seed_model_and_key(client)
        obs = cast(ObservabilityService, app.state.observability_service)

        sse_body = (
            'data: {"id":"cmpl-1","object":"chat.completion.chunk","created":1730000000,'
            '"model":"trace-model","choices":[{"index":0,"delta":{"content":"Hello"}}]}\n\n'
            'data: {"id":"cmpl-1","object":"chat.completion.chunk","created":1730000000,'
            '"model":"trace-model","choices":[],"usage":'
            '{"prompt_tokens":15,"completion_tokens":40,"total_tokens":55}}\n\n'
            "data: [DONE]\n\n"
        )
        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(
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
                    "messages": [{"role": "user", "content": "hello"}],
                },
            )
        assert resp.status_code == 200
        trace_id = resp.headers["X-Maas-Trace-Id"]
        await obs.flush()

        r_detail = await client.get(f"/admin/v1/traces/{trace_id}", headers=ADMIN_HEADERS)
        assert r_detail.status_code == 200
        detail = r_detail.json()
        assert detail["trace_id"] == trace_id
        assert detail["requested_model"] == "auto"
        assert detail["selected_model"] == "trace-model"
        assert detail["fallback_used"] is False
        assert detail["gateway_overhead_ms"] >= 0
        assert detail["ttft_ms"] is not None and detail["ttft_ms"] >= 0
        assert detail["tpot_ms"] is not None and detail["tpot_ms"] >= 0
        assert detail["prompt_tokens"] == 15
        assert detail["completion_tokens"] == 40
        assert detail["status_code"] == 200


async def test_obs03_traces_pagination_and_stats_overview_200(tmp_path: Path) -> None:
    """OBS-03: GET /admin/v1/traces paginates and /admin/v1/stats/overview aggregates stats."""
    async for app, client in _make_app_client(tmp_path, name="trace_page.db"):
        headers = await _seed_model_and_key(client)
        obs = cast(ObservabilityService, app.state.observability_service)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(
                side_effect=[
                    httpx.Response(200, json=_ok_body()),
                    httpx.Response(200, json=_ok_body()),
                    httpx.Response(503, text="upstream down"),
                ]
            )
            for _ in range(3):
                await client.post(
                    "/v1/chat/completions",
                    headers=headers,
                    json={"model": "trace-model", "messages": [{"role": "user", "content": "hi"}]},
                )
        await obs.flush()

        seen: list[str] = []
        cursor: str | None = None
        while True:
            params: dict[str, str | int] = {"limit": 2}
            if cursor is not None:
                params["cursor"] = cursor
            r_list = await client.get("/admin/v1/traces", headers=ADMIN_HEADERS, params=params)
            assert r_list.status_code == 200
            page = r_list.json()
            seen.extend(item["trace_id"] for item in page["data"])
            if not page["has_more"]:
                break
            cursor = page["next_cursor"]
        assert len(seen) == 3
        assert len(set(seen)) == 3

        r_stats = await client.get("/admin/v1/stats/overview", headers=ADMIN_HEADERS)
        assert r_stats.status_code == 200
        stats = r_stats.json()
        assert stats["total_requests"] == 3
        assert stats["error_requests"] == 1
        assert stats["total_prompt_tokens"] == 24
        assert stats["total_completion_tokens"] == 16


async def test_obs03_missing_trace_returns_404(tmp_path: Path) -> None:
    """OBS-03: unknown trace_id returns 404 trace_not_found."""
    async for _app, client in _make_app_client(tmp_path, name="trace_404.db"):
        resp = await client.get("/admin/v1/traces/nonexistent-trace", headers=ADMIN_HEADERS)
        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "trace_not_found"


async def test_obs03_trace_write_failure_does_not_affect_chat(tmp_path: Path) -> None:
    """OBS-03: DB error in background trace worker never affects the main chat response."""
    async for app, client in _make_app_client(tmp_path, name="trace_err.db"):
        headers = await _seed_model_and_key(client)
        obs = cast(ObservabilityService, app.state.observability_service)

        async def _broken_insert(_record: Any) -> Any:
            raise RuntimeError("simulated trace DB outage")

        obs._repo.insert_trace = _broken_insert  # type: ignore[method-assign]

        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "trace-model", "messages": [{"role": "user", "content": "hi"}]},
            )
        assert resp.status_code == 200
        await obs.flush()
