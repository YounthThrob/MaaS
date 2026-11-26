"""Integration tests for reasoning content normalization (non-streaming & SSE, ADP-05)."""

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

import httpx
import respx
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_TOKEN = "test-admin-token-reasoning"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
UPSTREAM_URL = "http://127.0.0.1:8951/v1/chat/completions"


async def _make_client(
    tmp_path: Path,
    *,
    name: str,
    reasoning_mode: Literal["separate", "strip", "passthrough"] = "separate",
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
        key_hash_salt=SecretStr("reasoning-salt"),
        healthcheck_enabled=False,
        adapter_reasoning_mode=reasoning_mode,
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
            "model_id": "deepseek-r1-local",
            "provider": "vllm",
            "upstream_model": "DeepSeek-R1-Distill-Qwen-14B",
            "api_base": "http://127.0.0.1:8951/v1",
            "context_window": 8192,
            "max_output_tokens": 4096,
            "capabilities": {"chat": True, "streaming": True, "reasoning": True},
            "quality_tier": 5,
            "baseline_ttft_ms": 300,
            "deployment_region": "cn-local",
            "deployment_type": "private_gpu",
            "compliance_level": "L3_CONFIDENTIAL",
        },
    )
    assert r_m.status_code == 201

    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-rsn"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-rsn"},
        )
    ).json()
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": ten["id"],
                "cost_center_id": cc["id"],
                "allowed_models": ["deepseek-r1-local"],
                "max_compliance_level": "L3_CONFIDENTIAL",
            },
        )
    ).json()
    return {"Authorization": f"Bearer {issued['api_key']}"}


def _reasoning_response() -> dict[str, Any]:
    return {
        "id": "chatcmpl-r1-1",
        "object": "chat.completion",
        "created": 1730000000,
        "model": "DeepSeek-R1-Distill-Qwen-14B",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "content": "<think>step 1</think>Final answer",
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
    }


async def test_adp05_api_non_streaming_separate_and_strip_200(tmp_path: Path) -> None:
    """ADP-05: separate extracts reasoning_content while strip returns only clean content."""
    async for client in _make_client(tmp_path, name="rsn_sep.db", reasoning_mode="separate"):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(
                return_value=httpx.Response(200, json=_reasoning_response())
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "deepseek-r1-local", "messages": [{"role": "user", "content": "q"}]},
            )
        assert resp.status_code == 200
        msg = resp.json()["choices"][0]["message"]
        assert msg["content"] == "Final answer"
        assert msg["reasoning_content"] == "step 1"

    async for client in _make_client(tmp_path, name="rsn_strip.db", reasoning_mode="strip"):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(
                return_value=httpx.Response(200, json=_reasoning_response())
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "deepseek-r1-local", "messages": [{"role": "user", "content": "q"}]},
            )
        assert resp.status_code == 200
        msg = resp.json()["choices"][0]["message"]
        assert msg["content"] == "Final answer"
        assert "reasoning_content" not in msg


async def test_adp05_api_streaming_split_think_tags_200(tmp_path: Path) -> None:
    """ADP-05: SSE stream separates <think>...</think> split across adjacent chunks."""
    async for client in _make_client(tmp_path, name="rsn_stream.db", reasoning_mode="separate"):
        headers = await _seed_model_and_key(client)
        frames = [
            "<thi",
            "nk>plan</th",
            "ink>Hello",
        ]
        sse_lines = []
        for idx, text in enumerate(frames):
            chunk = {
                "id": "cmpl-r1-s",
                "object": "chat.completion.chunk",
                "created": 1730000000,
                "model": "DeepSeek-R1-Distill-Qwen-14B",
                "choices": [{"index": idx * 0, "delta": {"content": text}}],
            }
            sse_lines.append(f"data: {json.dumps(chunk)}\n\n")
        sse_lines.append("data: [DONE]\n\n")
        sse_body = "".join(sse_lines)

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
                    "model": "deepseek-r1-local",
                    "stream": True,
                    "messages": [{"role": "user", "content": "think"}],
                },
            )

        assert resp.status_code == 200
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        for line in resp.text.splitlines():
            if not line.startswith("data: "):
                continue
            raw = line[len("data: ") :].strip()
            if raw == "[DONE]":
                continue
            delta = json.loads(raw)["choices"][0]["delta"]
            if "content" in delta:
                content_parts.append(delta["content"])
            if "reasoning_content" in delta:
                reasoning_parts.append(delta["reasoning_content"])

        assert "".join(reasoning_parts) == "plan"
        assert "".join(content_parts) == "Hello"
