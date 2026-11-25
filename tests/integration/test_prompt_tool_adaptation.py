"""End-to-end integration tests for Qwen Prompt & Tool Calling adaptation (ADP-01~03)."""

import asyncio
import json
import re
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
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-token-prompt-tool"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
VLLM_URL = "http://127.0.0.1:8000/v1/chat/completions"
QWEN_API_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

WEATHER_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Query weather",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string"}},
                "required": ["city"],
            },
        },
    }
]


async def _make_client(
    tmp_path: Path,
    *,
    name: str = "prompt_tool.db",
    tool_call_fallback_mode: str = "error",
    scene_system_prompts: dict[str, str] | None = None,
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
        key_hash_salt=SecretStr("prompt-tool-salt"),
        tool_call_fallback_mode=tool_call_fallback_mode,  # type: ignore[arg-type]
        scene_system_prompts=scene_system_prompts or {},
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


async def _seed_model_and_key(
    client: httpx.AsyncClient,
    *,
    model_id: str = "qwen-14b-private",
    provider: str = "vllm",
    upstream_model: str = "Qwen2.5-14B-Instruct-AWQ",
    api_base: str = "http://127.0.0.1:8000/v1",
    tool_calling: bool = True,
    deployment_type: str = "private_gpu",
    compliance_level: str = "L3_CONFIDENTIAL",
) -> dict[str, str]:
    r_m = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": model_id,
            "provider": provider,
            "upstream_model": upstream_model,
            "api_base": api_base,
            "context_window": 8192,
            "max_output_tokens": 4096,
            "capabilities": {
                "chat": True,
                "streaming": True,
                "tool_calling": tool_calling,
                "json_schema": True,
                "vision": False,
                "reasoning": False,
            },
            "quality_tier": 4,
            "baseline_ttft_ms": 350,
            "deployment_region": "cn-xinjiang-private",
            "deployment_type": deployment_type,
            "compliance_level": compliance_level,
        },
    )
    assert r_m.status_code == 201

    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-adp"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-adp"},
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


async def test_adp01_qwen_vllm_developer_role_and_tool_calling(tmp_path: Path) -> None:
    """ADP-01/02/03: Qwen on vLLM converts developer->system, merges scene, normalizes tools."""
    async for client in _make_client(
        tmp_path,
        name="qwen_vllm.db",
        scene_system_prompts={"coding": "You are a precise coding assistant."},
    ):
        headers = await _seed_model_and_key(client)
        upstream_resp = {
            "id": "chatcmpl-qwen-1",
            "object": "chat.completion",
            "created": 1700000400,
            "model": "Qwen2.5-14B-Instruct-AWQ",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "function": {
                                    "name": "get_weather",
                                    "arguments": {"city": "Beijing"},
                                }
                            }
                        ],
                    },
                    "finish_reason": "stop",
                }
            ],
        }
        with respx.mock as router:
            route = router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=upstream_resp))
            resp = await client.post(
                "/v1/chat/completions",
                headers={**headers, "X-Maas-Scene": "coding"},
                json={
                    "model": "qwen-14b-private",
                    "messages": [
                        {"role": "developer", "content": "Use Python 3.10+"},
                        {"role": "user", "content": "Check Beijing weather"},
                    ],
                    "tools": WEATHER_TOOLS,
                    "tool_choice": "auto",
                },
            )
            sent = json.loads(route.calls[0].request.content)
            assert sent["messages"] == [
                {
                    "role": "system",
                    "content": "You are a precise coding assistant.\n\nUse Python 3.10+",
                },
                {"role": "user", "content": "Check Beijing weather"},
            ]
            assert sent["tools"] == WEATHER_TOOLS
            assert sent["tool_choice"] == "auto"

        assert resp.status_code == 200
        choice = resp.json()["choices"][0]
        assert choice["finish_reason"] == "tool_calls"
        tc = choice["message"]["tool_calls"][0]
        assert tc["id"].startswith("call_")
        assert tc["type"] == "function"
        assert tc["function"]["arguments"] == '{"city":"Beijing"}'


async def test_adp01_qwen_provider_explicit_adaptation(tmp_path: Path) -> None:
    """ADP-01: Model with explicit provider='qwen' triggers QwenAdapter adaptation."""
    async for client in _make_client(tmp_path, name="qwen_provider.db"):
        headers = await _seed_model_and_key(
            client,
            model_id="qwen-max",
            provider="qwen",
            upstream_model="qwen-max",
            api_base="https://dashscope.aliyuncs.com/compatible-mode/v1",
            deployment_type="public_api",
            compliance_level="L1_PUBLIC",
        )
        upstream_resp = {
            "id": "chatcmpl-qmax",
            "object": "chat.completion",
            "created": 1700000401,
            "model": "qwen-max",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": "Done"},
                    "finish_reason": "stop",
                }
            ],
        }
        with respx.mock as router:
            route = router.post(QWEN_API_URL).mock(
                return_value=httpx.Response(200, json=upstream_resp)
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "qwen-max",
                    "messages": [
                        {"role": "system", "content": "S1"},
                        {"role": "developer", "content": "D1"},
                        {"role": "user", "content": "U1"},
                    ],
                    "tools": WEATHER_TOOLS,
                },
            )
            sent = json.loads(route.calls[0].request.content)
            assert sent["messages"] == [
                {"role": "system", "content": "S1\n\nD1"},
                {"role": "user", "content": "U1"},
            ]
        assert resp.status_code == 200


async def test_adp03_e2e_tools_not_supported_and_malformed_upstream_502(tmp_path: Path) -> None:
    """ADP-03: E2E 400 tools_not_supported and 502 upstream_error on malformed tool_calls."""
    async for client in _make_client(tmp_path, name="tools_err.db"):
        headers = await _seed_model_and_key(
            client,
            model_id="qwen-base-no-tools",
            tool_calling=False,
        )
        with respx.mock(assert_all_called=False) as router:
            route = router.post(VLLM_URL).mock(return_value=httpx.Response(200))
            r400 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "qwen-base-no-tools",
                    "messages": [{"role": "user", "content": "hi"}],
                    "tools": WEATHER_TOOLS,
                },
            )
            assert not route.called
        assert r400.status_code == 400
        assert r400.json()["error"]["type"] == "invalid_request_error"
        assert r400.json()["error"]["code"] == "tools_not_supported"
        assert HEX32_PATTERN.match(r400.headers["X-Maas-Trace-Id"])

        # Also test malformed tool_calls from upstream -> 502
        headers2 = await _seed_model_and_key(
            client,
            model_id="qwen-14b-tools",
            tool_calling=True,
        )
        bad_upstream = {
            "id": "chatcmpl-bad",
            "object": "chat.completion",
            "created": 1700000402,
            "model": "Qwen2.5-14B-Instruct-AWQ",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "get_weather", "arguments": "{broken_json"},
                            }
                        ],
                    },
                    "finish_reason": "tool_calls",
                }
            ],
        }
        with respx.mock as router:
            router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=bad_upstream))
            r502 = await client.post(
                "/v1/chat/completions",
                headers=headers2,
                json={
                    "model": "qwen-14b-tools",
                    "messages": [{"role": "user", "content": "hi"}],
                    "tools": WEATHER_TOOLS,
                },
            )
        assert r502.status_code == 502
        assert r502.json()["error"]["code"] == "upstream_error"
        assert HEX32_PATTERN.match(r502.headers["X-Maas-Trace-Id"])


async def test_adp03_e2e_prompt_json_fallback(tmp_path: Path) -> None:
    """ADP-03: Prompt JSON fallback strips tools, injects prompt, and parses tool_calls."""
    async for client in _make_client(
        tmp_path,
        name="prompt_json.db",
        tool_call_fallback_mode="prompt_json",
    ):
        headers = await _seed_model_and_key(
            client,
            model_id="legacy-qwen-7b",
            tool_calling=False,
        )
        upstream_resp = {
            "id": "chatcmpl-fb",
            "object": "chat.completion",
            "created": 1700000403,
            "model": "Qwen2.5-14B-Instruct-AWQ",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(
                            {
                                "tool_calls": [
                                    {"name": "get_weather", "arguments": {"city": "Urumqi"}}
                                ]
                            }
                        ),
                    },
                    "finish_reason": "stop",
                }
            ],
        }
        with respx.mock as router:
            route = router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=upstream_resp))
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "legacy-qwen-7b",
                    "messages": [{"role": "user", "content": "Urumqi weather?"}],
                    "tools": WEATHER_TOOLS,
                },
            )
            sent = json.loads(route.calls[0].request.content)
            assert "tools" not in sent
            assert "tool_choice" not in sent
            assert sent["messages"][0]["role"] == "system"
            assert "get_weather" in sent["messages"][0]["content"]

        assert resp.status_code == 200
        choice = resp.json()["choices"][0]
        assert choice["finish_reason"] == "tool_calls"
        assert choice["message"]["tool_calls"][0]["function"]["name"] == "get_weather"
        assert json.loads(choice["message"]["tool_calls"][0]["function"]["arguments"]) == {
            "city": "Urumqi"
        }
