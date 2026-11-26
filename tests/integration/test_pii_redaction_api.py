"""Integration tests for tenant safety policy API and PII redaction pipeline (SAF-01, SAF-02)."""

import asyncio
import json
from pathlib import Path
from typing import Any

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


async def _bootstrap_env(
    client: httpx.AsyncClient,
) -> tuple[str, str]:
    """Create model, tenant, cost center, and virtual key; return (tenant_id, api_key)."""
    m_resp = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": "pii-test-model",
            "provider": "openai",
            "upstream_model": "gpt-4o-mini",
            "api_base": "https://pii-upstream.example.com/v1",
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
    assert m_resp.status_code == 201, m_resp.text
    t_resp = await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-pii"})
    tenant_id = t_resp.json()["id"]
    cc_resp = await client.post(
        "/admin/v1/cost-centers",
        headers=ADMIN_HEADERS,
        json={"tenant_id": tenant_id, "name": "cc-pii"},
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
    return tenant_id, k_resp.json()["api_key"]


@pytest.mark.asyncio
@respx.mock
async def test_saf01_saf02_pseudonymize_non_streaming_and_sse_and_no_trace_leak(
    tmp_path: Path,
) -> None:
    """SAF-01/02: Pseudonymize PII before upstream and restore in non-streaming and SSE."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'pii_pseudo.db').as_posix()}"
    await _run_migrations(db_url)
    app = create_app(
        Settings(
            database_url=db_url,
            admin_master_token=SecretStr("test-admin-token"),
            models_config="",
            healthcheck_enabled=False,
        )
    )

    captured_payloads: list[dict[str, Any]] = []

    def _mock_upstream(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(body)
        if body.get("stream"):
            sse = (
                'data: {"id":"c1","object":"chat.completion.chunk","created":1,'
                '"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"role":"assistant",'
                '"content":"已发送至 [PII_"},"finish_reason":null}]}\n\n'
                'data: {"id":"c1","object":"chat.completion.chunk","created":1,'
                '"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":"PHONE_1] 完成"},'
                '"finish_reason":"stop"}]}\n\n'
                "data: [DONE]\n\n"
            )
            return httpx.Response(200, headers={"content-type": "text/event-stream"}, text=sse)
        return httpx.Response(
            200,
            json={
                "id": "chatcmpl-1",
                "object": "chat.completion",
                "created": 1700000000,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "确认给 [PII_PHONE_1] 发短信"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
            },
        )

    respx.post("https://pii-upstream.example.com/v1/chat/completions").mock(
        side_effect=_mock_upstream
    )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        tenant_id, api_key = await _bootstrap_env(client)
        # Warm auth cache before updating safety policy to verify cache invalidation
        await client.get("/v1/models", headers={"Authorization": f"Bearer {api_key}"})

        put_resp = await client.put(
            f"/admin/v1/tenants/{tenant_id}/safety-policy",
            headers=ADMIN_HEADERS,
            json={"pii_action": "pseudonymize", "pii_types": ["phone", "email"]},
        )
        assert put_resp.status_code == 200
        assert put_resp.json()["pii_action"] == "pseudonymize"

        get_resp = await client.get(
            f"/admin/v1/tenants/{tenant_id}/safety-policy",
            headers=ADMIN_HEADERS,
        )
        assert get_resp.status_code == 200
        assert get_resp.json()["pii_types"] == ["phone", "email"]

        # Non-streaming pseudonymize + restore
        chat_resp = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "pii-test-model",
                "messages": [{"role": "user", "content": "请帮我给手机号 13812345678 发确认短信"}],
            },
        )
        assert chat_resp.status_code == 200
        assert captured_payloads[0]["messages"][0]["content"] == (
            "请帮我给手机号 [PII_PHONE_1] 发确认短信"
        )
        assert chat_resp.json()["choices"][0]["message"]["content"] == ("确认给 13812345678 发短信")

        # SSE streaming pseudonymize + cross-chunk restore
        sse_resp = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "pii-test-model",
                "stream": True,
                "messages": [{"role": "user", "content": "通知 13812345678"}],
            },
        )
        assert sse_resp.status_code == 200
        assert captured_payloads[1]["messages"][0]["content"] == "通知 [PII_PHONE_1]"
        content_parts: list[str] = []
        for line in sse_resp.text.splitlines():
            if line.startswith("data: ") and line != "data: [DONE]":
                chunk_obj = json.loads(line[6:])
                delta_c = chunk_obj["choices"][0]["delta"].get("content")
                if isinstance(delta_c, str):
                    content_parts.append(delta_c)
        assert "".join(content_parts) == "已发送至 13812345678 完成"

        # Trace must record safety_events without plaintext PII
        await asyncio.sleep(0.1)
        trace_id = chat_resp.headers["X-Maas-Trace-Id"]
        trace_resp = await client.get(f"/admin/v1/traces/{trace_id}", headers=ADMIN_HEADERS)
        assert trace_resp.status_code == 200
        trace_json = trace_resp.json()
        assert "13812345678" not in json.dumps(trace_json)
        assert trace_json["safety_events"][0]["rule_type"] == "pii_pseudonymize"


@pytest.mark.asyncio
@respx.mock
async def test_saf02_pii_block_returns_400_and_increments_metric(tmp_path: Path) -> None:
    """SAF-02: block policy rejects PII request with 400, skips upstream, increments metric."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'pii_block.db').as_posix()}"
    await _run_migrations(db_url)
    app = create_app(
        Settings(
            database_url=db_url,
            admin_master_token=SecretStr("test-admin-token"),
            models_config="",
            healthcheck_enabled=False,
        )
    )
    upstream_route = respx.post("https://pii-upstream.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(200, json={})
    )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        tenant_id, api_key = await _bootstrap_env(client)
        await client.put(
            f"/admin/v1/tenants/{tenant_id}/safety-policy",
            headers=ADMIN_HEADERS,
            json={"pii_action": "block"},
        )

        resp = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "pii-test-model",
                "messages": [{"role": "user", "content": "联系 13812345678"}],
            },
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "safety_policy_violation"
        assert not upstream_route.called

        metrics_resp = await client.get("/metrics")
        assert metrics_resp.status_code == 200
        assert (
            f'maas_safety_blocks_total{{rule_type="pii_blocked",tenant="{tenant_id}"}} 1.0'
            in metrics_resp.text
        )
