"""End-to-end integration tests for POST /v1/chat/completions proxy (GW-03, ADP-01, PRD §5.1)."""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-token-chat-proxy"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
VLLM_URL = "http://127.0.0.1:8000/v1/chat/completions"
DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"


def _vllm_ok_payload() -> dict[str, Any]:  # Any: mock upstream JSON payload
    return {
        "id": "chatcmpl-vllm-001",
        "object": "chat.completion",
        "created": 1700000100,
        "model": "Qwen2.5-14B-Instruct-AWQ",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": "Hello from RTX 4090!"},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 6, "total_tokens": 16},
    }


@pytest.fixture
async def app_and_client(
    tmp_path: Path,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """Provide migrated SQLite FastAPI app & AsyncClient; verify http_client lifecycle."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'chat_proxy.db').as_posix()}"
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
        key_hash_salt=SecretStr("chat-proxy-salt"),
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        assert isinstance(app.state.http_client, httpx.AsyncClient)
        assert not app.state.http_client.is_closed
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield app, ac
    assert app.state.http_client.is_closed


async def _register_model(
    client: httpx.AsyncClient,
    model_id: str,
    **overrides: Any,  # Any: test model overrides
) -> None:
    payload: dict[str, Any] = {
        "model_id": model_id,
        "provider": "vllm",
        "upstream_model": "Qwen2.5-14B-Instruct-AWQ",
        "api_base": "http://127.0.0.1:8000",
        "api_key_ref": None,
        "context_window": 8192,
        "max_output_tokens": 4096,
        "quality_tier": 4,
        "baseline_ttft_ms": 350,
        "deployment_region": "cn-xinjiang-private",
        "deployment_type": "private_gpu",
        "compliance_level": "L3_CONFIDENTIAL",
        "health_status": "active",
    }
    payload.update(overrides)
    r = await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=payload)
    assert r.status_code == 201


async def _issue_key(
    client: httpx.AsyncClient,
    allowed_models: list[str] | None = None,
) -> dict[str, str]:
    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-chat"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-chat"},
        )
    ).json()
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": ten["id"],
                "cost_center_id": cc["id"],
                "allowed_models": allowed_models if allowed_models is not None else ["*"],
            },
        )
    ).json()
    return {"Authorization": f"Bearer {issued['api_key']}"}


async def test_gw03_chat_unauthenticated_returns_401(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-03: Unauthenticated POST /v1/chat/completions returns 401 invalid_api_key."""
    _, client = app_and_client
    with respx.mock(assert_all_called=False) as router:
        route = router.post(VLLM_URL).mock(
            return_value=httpx.Response(200, json=_vllm_ok_payload())
        )
        resp = await client.post(
            "/v1/chat/completions",
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert resp.status_code == 401
        assert resp.json()["error"]["code"] == "invalid_api_key"
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        assert not route.called


async def test_prd51_chat_invalid_request_returns_400(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """PRD §5.1: Empty messages or missing model returns 400 invalid_request_error."""
    _, client = app_and_client
    headers = await _issue_key(client)
    for bad_body in (
        {"model": "qwen-14b-private", "messages": []},
        {"messages": [{"role": "user", "content": "hi"}]},
    ):
        resp = await client.post("/v1/chat/completions", headers=headers, json=bad_body)
        assert resp.status_code == 400
        assert resp.json()["error"]["type"] == "invalid_request_error"


async def test_prd51_chat_streaming_not_supported_returns_400(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """PRD §5.1: stream=true on non-streaming model returns 400 without hitting upstream."""
    _, client = app_and_client
    await _register_model(
        client,
        "qwen-14b-private",
        capabilities={"chat": True, "streaming": False},
    )
    headers = await _issue_key(client)
    with respx.mock(assert_all_called=False) as router:
        route = router.post(VLLM_URL).mock(
            return_value=httpx.Response(200, json=_vllm_ok_payload())
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
        )
        assert resp.status_code == 400
        assert resp.json()["error"]["code"] == "streaming_not_supported"
        assert not route.called


async def test_prd51_chat_unregistered_or_auto_model_returns_404(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """PRD §5.1: Unregistered model returns 404 model_not_found."""
    _, client = app_and_client
    headers = await _issue_key(client)
    resp = await client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "unknown-model", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["type"] == "invalid_request_error"
    assert resp.json()["error"]["code"] == "model_not_found"


async def test_prd51_chat_disabled_model_returns_503(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """PRD §5.1: Disabled model returns 503 model_unavailable."""
    _, client = app_and_client
    await _register_model(client, "qwen-14b-disabled", health_status="disabled")
    headers = await _issue_key(client, allowed_models=["qwen-14b-disabled"])
    resp = await client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "qwen-14b-disabled", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 503
    assert resp.json()["error"]["type"] == "api_error"
    assert resp.json()["error"]["code"] == "model_unavailable"


async def test_gw03_model_not_allowed_returns_403(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-03: Virtual key restricted to ['qwen-14b'] gets 403 model_not_allowed for deepseek-r1."""
    _, client = app_and_client
    await _register_model(client, "qwen-14b")
    await _register_model(
        client,
        "deepseek-r1",
        provider="deepseek",
        api_base="https://api.deepseek.com/v1",
        deployment_type="public_api",
        compliance_level="L1_PUBLIC",
    )
    headers = await _issue_key(client, allowed_models=["qwen-14b"])
    with respx.mock(assert_all_called=False) as router:
        route = router.post(DEEPSEEK_URL).mock(
            return_value=httpx.Response(200, json=_vllm_ok_payload())
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "deepseek-r1", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert resp.status_code == 403
        assert resp.json()["error"]["type"] == "invalid_request_error"
        assert resp.json()["error"]["code"] == "model_not_allowed"
        assert not route.called


async def test_gw03_wildcard_allowed_models_succeeds(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """GW-03: Wildcard '*' key succeeds against active registered model."""
    _, client = app_and_client
    await _register_model(client, "qwen-14b-private")
    headers = await _issue_key(client, allowed_models=["*"])
    with respx.mock as router:
        router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=_vllm_ok_payload()))
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert resp.status_code == 200


async def test_prd51_chat_success_returns_maas_headers(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """PRD §5.1: Successful chat response includes all X-Maas-* headers."""
    _, client = app_and_client
    await _register_model(client, "qwen-14b-private")
    headers = await _issue_key(client)
    with respx.mock as router:
        router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=_vllm_ok_payload()))
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert resp.status_code == 200
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
    assert resp.headers["X-Maas-Model-Used"] == "qwen-14b-private"
    assert resp.headers["X-Maas-Fallback-Used"] == "false"
    assert json.loads(resp.headers["X-Maas-Route-Reason"]) == {
        "strategy": "explicit",
        "selected": "qwen-14b-private",
        "compliance": "L1_PUBLIC",
        "candidates": 1,
        "fallback_chain": ["qwen-14b-private"],
    }


async def test_adp01_vllm_non_streaming_chat_proxy_succeeds(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-01: Zero-change vLLM chat proxy translates upstream_model and normalizes model_id."""
    _, client = app_and_client
    await _register_model(client, "qwen-14b-private")
    headers = await _issue_key(client)
    with respx.mock as router:
        route = router.post(VLLM_URL).mock(
            return_value=httpx.Response(200, json=_vllm_ok_payload())
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "Hello"}],
                "temperature": 0.5,
            },
        )
        sent_body = json.loads(route.calls[0].request.content)
        assert sent_body["model"] == "Qwen2.5-14B-Instruct-AWQ"
        assert sent_body["temperature"] == 0.5

    assert resp.status_code == 200
    body = resp.json()
    assert body["model"] == "qwen-14b-private"
    assert body["choices"][0]["message"]["content"] == "Hello from RTX 4090!"
    assert body["usage"]["total_tokens"] == 16


async def test_adp01_upstream_api_key_ref_injected_and_not_leaked(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADP-01: Upstream secret ref is resolved into Authorization header and never leaked."""
    secret = "sk-fake-deepseek-upstream-secret-999"
    monkeypatch.setenv("DEEPSEEK_API_KEY", secret)
    _, client = app_and_client
    await _register_model(
        client,
        "deepseek-chat",
        provider="deepseek",
        upstream_model="deepseek-chat",
        api_base="https://api.deepseek.com/v1",
        api_key_ref="DEEPSEEK_API_KEY",
        deployment_type="public_api",
        compliance_level="L1_PUBLIC",
    )
    headers = await _issue_key(client)
    with respx.mock as router:
        route = router.post(DEEPSEEK_URL).mock(
            return_value=httpx.Response(200, json=_vllm_ok_payload())
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "deepseek-chat", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert route.calls[0].request.headers["Authorization"] == f"Bearer {secret}"

    assert resp.status_code == 200
    assert secret not in resp.text
    assert secret not in str(resp.headers)


async def test_adp01_empty_api_key_ref_omits_auth_header(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADP-01: Local vLLM model with empty api_key_ref or empty env omits Authorization header."""
    monkeypatch.setenv("VLLM_LOCAL_API_KEY", "")
    _, client = app_and_client
    await _register_model(client, "qwen-14b-private", api_key_ref="VLLM_LOCAL_API_KEY")
    headers = await _issue_key(client)
    with respx.mock as router:
        route = router.post(VLLM_URL).mock(
            return_value=httpx.Response(200, json=_vllm_ok_payload())
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert "Authorization" not in route.calls[0].request.headers
    assert resp.status_code == 200


async def test_adp01_unregistered_provider_adapter_returns_502(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-01: Reserved provider without registered adapter (anthropic) returns 502."""
    _, client = app_and_client
    await _register_model(
        client,
        "claude-reserved",
        provider="anthropic",
        upstream_model="claude-3-5-sonnet",
        api_base="https://api.anthropic.com",
        deployment_type="public_api",
        compliance_level="L1_PUBLIC",
    )
    headers = await _issue_key(client)
    resp = await client.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "claude-reserved", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 502
    assert resp.json()["error"]["type"] == "api_error"
    assert resp.json()["error"]["code"] == "upstream_error"


async def test_adp01_upstream_5xx_or_connect_error_returns_502(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-01: Upstream 500 or ConnectError returns 502 upstream_error with X-Maas-Trace-Id."""
    _, client = app_and_client
    await _register_model(client, "qwen-14b-private")
    headers = await _issue_key(client)

    with respx.mock as router:
        router.post(VLLM_URL).mock(return_value=httpx.Response(500, text="internal error"))
        r500 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert r500.status_code == 502
    assert r500.json()["error"]["type"] == "api_error"
    assert r500.json()["error"]["code"] == "upstream_error"
    assert HEX32_PATTERN.match(r500.headers["X-Maas-Trace-Id"])

    with respx.mock as router:
        router.post(VLLM_URL).mock(side_effect=httpx.ConnectError("connection reset"))
        r_net = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert r_net.status_code == 502
    assert r_net.json()["error"]["code"] == "upstream_error"


async def test_adp01_upstream_timeout_returns_504(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-01: Upstream timeout returns 504 upstream_timeout with X-Maas-Trace-Id."""
    _, client = app_and_client
    await _register_model(client, "qwen-14b-private")
    headers = await _issue_key(client)
    with respx.mock as router:
        router.post(VLLM_URL).mock(side_effect=httpx.ReadTimeout("upstream slow"))
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert resp.status_code == 504
    assert resp.json()["error"]["type"] == "api_error"
    assert resp.json()["error"]["code"] == "upstream_timeout"
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])


async def test_adp01_upstream_400_returns_400_without_leaking_secrets(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADP-01: Upstream 400 returns 400 upstream_bad_request without leaking secrets."""
    secret = "sk-fake-deepseek-400-secret"
    monkeypatch.setenv("DEEPSEEK_API_KEY", secret)
    _, client = app_and_client
    await _register_model(
        client,
        "deepseek-chat",
        provider="deepseek",
        upstream_model="deepseek-chat",
        api_base="https://api.deepseek.com/v1",
        api_key_ref="DEEPSEEK_API_KEY",
        deployment_type="public_api",
        compliance_level="L1_PUBLIC",
    )
    headers = await _issue_key(client)
    with respx.mock as router:
        router.post(DEEPSEEK_URL).mock(
            return_value=httpx.Response(
                400,
                json={"error": {"message": "context length exceeded"}},
            )
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "deepseek-chat", "messages": [{"role": "user", "content": "hi"}]},
        )
    assert resp.status_code == 400
    assert resp.json()["error"]["type"] == "invalid_request_error"
    assert resp.json()["error"]["code"] == "upstream_bad_request"
    assert secret not in resp.text
