"""End-to-end integration tests for SSE streaming proxy (ADP-06, NFR-Streaming)."""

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
from maas_gateway.modules.adapters import StreamUsageSummary

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-token-streaming"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
VLLM_URL = "http://127.0.0.1:8000/v1/chat/completions"
DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"


def _sse_chunk(content: str, *, usage: dict[str, int] | None = None) -> bytes:
    payload: dict[str, Any] = {
        "id": "chatcmpl-sse-001",
        "object": "chat.completion.chunk",
        "created": 1700000200,
        "model": "Qwen2.5-14B-Instruct-AWQ",
        "choices": (
            [{"index": 0, "delta": {"content": content}, "finish_reason": None}] if content else []
        ),
    }
    if usage is not None:
        payload["usage"] = usage
    return f"data: {json.dumps(payload)}\n\n".encode()


class _ControlledByteStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], *, fail_after: int | None = None) -> None:
        self._chunks = chunks
        self._fail_after = fail_after
        self.closed = False
        self.emitted = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for idx, chunk in enumerate(self._chunks):
            if self._fail_after is not None and idx >= self._fail_after:
                raise httpx.ReadTimeout("mid-stream timeout")
            self.emitted += 1
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


@pytest.fixture
async def app_and_client(
    tmp_path: Path,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient]]:
    """Provide migrated SQLite app & AsyncClient for streaming E2E tests."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'streaming.db').as_posix()}"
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
        key_hash_salt=SecretStr("streaming-salt"),
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield app, ac


async def _register_model(
    client: httpx.AsyncClient,
    model_id: str = "qwen-14b-private",
    **overrides: Any,  # Any: model field overrides
) -> None:
    payload: dict[str, Any] = {
        "model_id": model_id,
        "provider": "vllm",
        "upstream_model": "Qwen2.5-14B-Instruct-AWQ",
        "api_base": "http://127.0.0.1:8000/v1",
        "api_key_ref": None,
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
        "baseline_ttft_ms": 350,
        "deployment_region": "cn-xinjiang-private",
        "deployment_type": "private_gpu",
        "compliance_level": "L3_CONFIDENTIAL",
        "health_status": "active",
    }
    payload.update(overrides)
    resp = await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=payload)
    assert resp.status_code == 201


async def _issue_key(client: httpx.AsyncClient) -> dict[str, str]:
    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-stream"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-stream"},
        )
    ).json()
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "cost_center_id": cc["id"], "allowed_models": ["*"]},
        )
    ).json()
    return {"Authorization": f"Bearer {issued['api_key']}"}


async def test_adp06_sse_streaming_chunks_and_headers(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-06: SSE stream forwards 3 normalized chunks + [DONE] with full SSE & X-Maas headers."""
    _, client = app_and_client
    await _register_model(client)
    headers = await _issue_key(client)
    stream_body = _ControlledByteStream(
        [_sse_chunk("Hel"), _sse_chunk("lo "), _sse_chunk("world!"), b"data: [DONE]\n\n"]
    )

    with respx.mock as router:
        router.post(VLLM_URL).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=stream_body,
            )
        )
        async with client.stream(
            "POST",
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "Say hello"}],
                "stream": True,
            },
        ) as resp:
            assert resp.status_code == 200
            assert resp.headers["content-type"].startswith("text/event-stream")
            assert resp.headers["cache-control"] == "no-cache"
            assert resp.headers["x-accel-buffering"] == "no"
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
            lines = [line async for line in resp.aiter_lines() if line.startswith("data: ")]

    assert len(lines) == 4
    assert lines[-1] == "data: [DONE]"
    contents = []
    for data_line in lines[:-1]:
        chunk = json.loads(data_line[len("data: ") :])
        assert chunk["model"] == "qwen-14b-private"
        contents.append(chunk["choices"][0]["delta"]["content"])
    assert "".join(contents) == "Hello world!"
    assert stream_body.closed is True


async def test_adp06_sse_streaming_no_secret_leak(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ADP-06: Cloud streaming injects upstream secret header and never leaks it downstream."""
    secret = "sk-fake-deepseek-stream-secret-777"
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
    stream_body = _ControlledByteStream([_sse_chunk("ok"), b"data: [DONE]\n\n"])

    with respx.mock as router:
        route = router.post(DEEPSEEK_URL).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=stream_body,
            )
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "deepseek-chat",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
        )
        assert route.calls[0].request.headers["Authorization"] == f"Bearer {secret}"

    assert resp.status_code == 200
    assert secret not in resp.text
    assert secret not in str(resp.headers)


async def test_adp06_injects_stream_options_include_usage(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-06: Automatically injects stream_options.include_usage=True and captures exact usage."""
    app, client = app_and_client
    await _register_model(client)
    headers = await _issue_key(client)
    summaries: list[StreamUsageSummary] = []
    app.state.chat_pipeline._on_stream_complete = summaries.append

    stream_body = _ControlledByteStream(
        [
            _sse_chunk("Hi"),
            _sse_chunk("", usage={"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17}),
            b"data: [DONE]\n\n",
        ]
    )

    with respx.mock as router:
        route = router.post(VLLM_URL).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=stream_body,
            )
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
        sent = json.loads(route.calls[0].request.content)
        assert sent["stream"] is True
        assert sent["stream_options"] == {"include_usage": True}

    assert resp.status_code == 200
    assert '"total_tokens":17' in resp.text
    assert len(summaries) == 1
    assert summaries[0].is_estimated is False
    assert summaries[0].total_tokens == 17


async def test_adp06_preserves_existing_stream_options_fields(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-06: Explicit stream_options fields are preserved alongside include_usage=True."""
    _, client = app_and_client
    await _register_model(client)
    headers = await _issue_key(client)
    stream_body = _ControlledByteStream([_sse_chunk("ok"), b"data: [DONE]\n\n"])

    with respx.mock as router:
        route = router.post(VLLM_URL).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=stream_body,
            )
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
                "stream_options": {"continuous_usage_stats": False},
            },
        )
        sent = json.loads(route.calls[0].request.content)
        assert sent["stream_options"] == {
            "continuous_usage_stats": False,
            "include_usage": True,
        }
    assert resp.status_code == 200


async def test_adp06_missing_usage_estimates_tokens(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-06: Missing upstream usage still completes SSE and emits estimated StreamUsageSummary."""
    app, client = app_and_client
    await _register_model(client)
    headers = await _issue_key(client)
    summaries: list[StreamUsageSummary] = []
    app.state.chat_pipeline._on_stream_complete = summaries.append

    stream_body = _ControlledByteStream(
        [_sse_chunk("Alpha "), _sse_chunk("Beta"), b"data: [DONE]\n\n"]
    )
    with respx.mock as router:
        router.post(VLLM_URL).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=stream_body,
            )
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "Write two words"}],
                "stream": True,
            },
        )

    assert resp.status_code == 200
    assert "data: [DONE]" in resp.text
    assert len(summaries) == 1
    assert summaries[0].is_estimated is True
    assert summaries[0].prompt_tokens > 0
    assert summaries[0].completion_tokens > 0


async def test_adp06_model_without_streaming_returns_400(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-06: Model with capabilities.streaming=False returns 400 without upstream call."""
    _, client = app_and_client
    await _register_model(
        client,
        "batch-only-model",
        capabilities={"chat": True, "streaming": False},
    )
    headers = await _issue_key(client)
    with respx.mock(assert_all_called=False) as router:
        route = router.post(VLLM_URL).mock(return_value=httpx.Response(200))
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "batch-only-model",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
        )
        assert not route.called

    assert resp.status_code == 400
    assert resp.json()["error"]["type"] == "invalid_request_error"
    assert resp.json()["error"]["code"] == "streaming_not_supported"
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])


async def test_nfr_streaming_client_disconnect_closes_upstream(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """NFR-Streaming: Early client close aborts downstream consumption and closes upstream."""
    _, client = app_and_client
    await _register_model(client)
    headers = await _issue_key(client)
    stream_body = _ControlledByteStream(
        [
            _sse_chunk("t1 "),
            _sse_chunk("t2 "),
            _sse_chunk("t3 "),
            _sse_chunk("t4 "),
            b"data: [DONE]\n\n",
        ]
    )

    with respx.mock as router:
        router.post(VLLM_URL).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=stream_body,
            )
        )
        async with client.stream(
            "POST",
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "count"}],
                "stream": True,
            },
        ) as resp:
            assert resp.status_code == 200
            received: list[str] = []
            async for line in resp.aiter_lines():
                if line.startswith("data: "):
                    received.append(line)
                    if len(received) == 2:
                        break

    assert len(received) == 2
    assert stream_body.closed is True


async def test_adp06_pre_stream_upstream_5xx_and_timeout_errors(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-06: Pre-stream upstream 503 returns HTTP 502 and timeout returns HTTP 504."""
    _, client = app_and_client
    await _register_model(client)
    headers = await _issue_key(client)

    with respx.mock as router:
        router.post(VLLM_URL).mock(return_value=httpx.Response(503, text="overloaded"))
        r503 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
        )
    assert r503.status_code == 502
    assert r503.json()["error"]["code"] == "upstream_error"
    assert HEX32_PATTERN.match(r503.headers["X-Maas-Trace-Id"])

    with respx.mock as router:
        router.post(VLLM_URL).mock(side_effect=httpx.ReadTimeout("handshake timeout"))
        r_to = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            },
        )
    assert r_to.status_code == 504
    assert r_to.json()["error"]["code"] == "upstream_timeout"
    assert HEX32_PATTERN.match(r_to.headers["X-Maas-Trace-Id"])


async def test_adp06_mid_stream_upstream_error_emits_sse_error_and_closes(
    app_and_client: tuple[FastAPI, httpx.AsyncClient],
) -> None:
    """ADP-06: Mid-stream timeout closes upstream and emits OpenAI error SSE frame."""
    _, client = app_and_client
    await _register_model(client)
    headers = await _issue_key(client)
    stream_body = _ControlledByteStream(
        [_sse_chunk("partial "), _sse_chunk("never")],
        fail_after=1,
    )

    with respx.mock as router:
        router.post(VLLM_URL).mock(
            return_value=httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                stream=stream_body,
            )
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

    assert resp.status_code == 200
    assert stream_body.closed is True
    data_lines = [line for line in resp.text.splitlines() if line.startswith("data: ")]
    assert len(data_lines) == 2
    err_obj = json.loads(data_lines[1][len("data: ") :])
    assert err_obj["error"]["type"] == "api_error"
    assert err_obj["error"]["code"] == "upstream_timeout"
