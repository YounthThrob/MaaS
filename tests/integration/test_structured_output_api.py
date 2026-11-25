"""End-to-end integration tests for structured output response_format adaptation (ADP-04)."""

import asyncio
import json
import re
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
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-token-structured-output"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
VLLM_URL = "http://127.0.0.1:8000/v1/chat/completions"
DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"

PERSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
    "required": ["name"],
}

PERSON_RESPONSE_FORMAT: dict[str, Any] = {
    "type": "json_schema",
    "json_schema": {
        "name": "person_info",
        "schema": PERSON_SCHEMA,
        "strict": True,
    },
}


async def _make_client(
    tmp_path: Path,
    *,
    name: str = "structured_output.db",
    validate_output: bool = False,
    vllm_mode: Literal["response_format", "guided_json"] = "response_format",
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
        key_hash_salt=SecretStr("structured-output-salt"),
        adapter_validate_structured_output=validate_output,
        adapter_vllm_guided_decoding_mode=vllm_mode,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


async def _seed_model_and_key(
    client: httpx.AsyncClient,
    *,
    model_id: str = "qwen2.5-14b-private",
    provider: str = "vllm",
    upstream_model: str = "Qwen2.5-14B-Instruct-AWQ",
    api_base: str = "http://127.0.0.1:8000/v1",
    json_schema: bool = True,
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
                "tool_calling": True,
                "json_schema": json_schema,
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
        await client.post(
            "/admin/v1/tenants",
            headers=ADMIN_HEADERS,
            json={"name": f"tenant-{model_id}"},
        )
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": f"cc-{model_id}"},
        )
    ).json()
    key_resp = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": ten["id"],
                "cost_center_id": cc["id"],
                "name": f"key-{model_id}",
                "allowed_models": [model_id],
            },
        )
    ).json()
    return {"Authorization": f"Bearer {key_resp['api_key']}"}


def _upstream_completion(
    *,
    model: str = "Qwen2.5-14B-Instruct-AWQ",
    content: str | None = '{"name":"Alice","age":30}',
    finish_reason: str = "stop",
    tool_calls: list[dict[str, Any]] | None = None,
    refusal: str | None = None,
) -> dict[str, Any]:
    msg: dict[str, Any] = {"role": "assistant", "content": content}
    if tool_calls is not None:
        msg["tool_calls"] = tool_calls
    if refusal is not None:
        msg["refusal"] = refusal
    return {
        "id": "chatcmpl-so-001",
        "object": "chat.completion",
        "created": 1730000000,
        "model": model,
        "choices": [{"index": 0, "message": msg, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
    }


async def test_adp04_api_invalid_response_format_400(tmp_path: Path) -> None:
    """ADP-04: malformed response_format is rejected at request validation with HTTP 400."""
    async for client in _make_client(tmp_path, name="invalid_rf.db"):
        headers = await _seed_model_and_key(client)
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen2.5-14b-private",
                "messages": [{"role": "user", "content": "hi"}],
                "response_format": {"type": "json_schema", "json_schema": {"name": "only_name"}},
            },
        )
        assert resp.status_code == 400
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        body = resp.json()
        assert body["error"]["type"] == "invalid_request_error"
        assert body["error"]["code"] == "invalid_request"


async def test_adp04_api_model_not_supported_400(tmp_path: Path) -> None:
    """ADP-04: model with json_schema=False returns 400 response_format_not_supported."""
    async for client in _make_client(tmp_path, name="unsupported.db"):
        headers = await _seed_model_and_key(
            client,
            model_id="plain-chat-model",
            json_schema=False,
        )
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "plain-chat-model",
                "messages": [{"role": "user", "content": "Extract JSON"}],
                "response_format": {"type": "json_object"},
            },
        )
        assert resp.status_code == 400
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        body = resp.json()
        assert body["error"]["type"] == "invalid_request_error"
        assert body["error"]["code"] == "response_format_not_supported"
        assert body["error"]["param"] == "response_format"


async def test_adp04_api_text_format_allowed_on_non_json_model_200(tmp_path: Path) -> None:
    """ADP-04: response_format.type='text' succeeds even when model json_schema=False."""
    async for client in _make_client(tmp_path, name="text_ok.db"):
        headers = await _seed_model_and_key(
            client,
            model_id="plain-chat-model",
            json_schema=False,
        )
        with respx.mock(assert_all_called=True) as mock:
            route = mock.post(VLLM_URL).mock(
                return_value=httpx.Response(200, json=_upstream_completion(content="Hello!"))
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "plain-chat-model",
                    "messages": [{"role": "user", "content": "Say hi"}],
                    "response_format": {"type": "text"},
                },
            )
        assert resp.status_code == 200
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        assert resp.headers["X-Maas-Model-Used"] == "plain-chat-model"
        sent = json.loads(route.calls[0].request.content)
        assert sent["response_format"] == {"type": "text"}


async def test_adp04_api_vllm_json_schema_passthrough_200(tmp_path: Path) -> None:
    """ADP-04: default vLLM mode passes through OpenAI json_schema with 'schema' intact."""
    async for client in _make_client(tmp_path, name="vllm_default.db"):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            route = mock.post(VLLM_URL).mock(
                return_value=httpx.Response(200, json=_upstream_completion())
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "qwen2.5-14b-private",
                    "messages": [{"role": "user", "content": "Extract Alice"}],
                    "response_format": PERSON_RESPONSE_FORMAT,
                },
            )
        assert resp.status_code == 200
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        assert resp.headers["X-Maas-Model-Used"] == "qwen2.5-14b-private"
        sent = json.loads(route.calls[0].request.content)
        assert "guided_json" not in sent
        assert sent["response_format"] == PERSON_RESPONSE_FORMAT


async def test_adp04_api_deepseek_json_object_passthrough_200(tmp_path: Path) -> None:
    """ADP-04: DeepSeek cloud model receives standard response_format.type='json_object'."""
    async for client in _make_client(tmp_path, name="deepseek.db", vllm_mode="guided_json"):
        headers = await _seed_model_and_key(
            client,
            model_id="deepseek-chat",
            provider="deepseek",
            upstream_model="deepseek-chat",
            api_base="https://api.deepseek.com/v1",
            deployment_type="public_api",
            compliance_level="L1_PUBLIC",
        )
        with respx.mock(assert_all_called=True) as mock:
            route = mock.post(DEEPSEEK_URL).mock(
                return_value=httpx.Response(
                    200, json=_upstream_completion(model="deepseek-chat", content='{"ok":true}')
                )
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "deepseek-chat",
                    "messages": [{"role": "user", "content": "Return json"}],
                    "response_format": {"type": "json_object"},
                },
            )
        assert resp.status_code == 200
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        assert resp.headers["X-Maas-Model-Used"] == "deepseek-chat"
        sent = json.loads(route.calls[0].request.content)
        assert sent["response_format"] == {"type": "json_object"}
        assert "guided_json" not in sent


async def test_adp04_api_vllm_guided_json_mode_200(tmp_path: Path) -> None:
    """ADP-04: vLLM guided_json mode sends top-level guided_json and drops response_format."""
    async for client in _make_client(tmp_path, name="vllm_guided.db", vllm_mode="guided_json"):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            route = mock.post(VLLM_URL).mock(
                return_value=httpx.Response(200, json=_upstream_completion())
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "qwen2.5-14b-private",
                    "messages": [{"role": "user", "content": "Extract Alice"}],
                    "response_format": PERSON_RESPONSE_FORMAT,
                },
            )
        assert resp.status_code == 200
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        assert resp.headers["X-Maas-Model-Used"] == "qwen2.5-14b-private"
        sent = json.loads(route.calls[0].request.content)
        assert "response_format" not in sent
        assert sent["guided_json"] == PERSON_SCHEMA


async def test_adp04_api_output_validation_valid_200(tmp_path: Path) -> None:
    """ADP-04: output validation enabled passes valid JSON object with HTTP 200."""
    async for client in _make_client(tmp_path, name="val_ok.db", validate_output=True):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            mock.post(VLLM_URL).mock(
                return_value=httpx.Response(
                    200, json=_upstream_completion(content='{"name":"Alice","age":30}')
                )
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "qwen2.5-14b-private",
                    "messages": [{"role": "user", "content": "Extract Alice"}],
                    "response_format": PERSON_RESPONSE_FORMAT,
                },
            )
        assert resp.status_code == 200
        assert resp.headers["X-Maas-Model-Used"] == "qwen2.5-14b-private"
        assert resp.json()["choices"][0]["message"]["content"] == '{"name":"Alice","age":30}'


async def test_adp04_api_output_validation_invalid_502(tmp_path: Path) -> None:
    """ADP-04: output validation enabled rejects invalid JSON with 502 invalid_structured_output."""
    async for client in _make_client(tmp_path, name="val_bad.db", validate_output=True):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            mock.post(VLLM_URL).mock(
                return_value=httpx.Response(
                    200, json=_upstream_completion(content="Here is your JSON: {broken")
                )
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "qwen2.5-14b-private",
                    "messages": [{"role": "user", "content": "Extract Alice"}],
                    "response_format": PERSON_RESPONSE_FORMAT,
                },
            )
        assert resp.status_code == 502
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        body = resp.json()
        assert body["error"]["type"] == "api_error"
        assert body["error"]["code"] == "invalid_structured_output"


async def test_adp04_api_output_validation_disabled_200(tmp_path: Path) -> None:
    """ADP-04: output validation disabled (default) passes through non-JSON content with 200."""
    async for client in _make_client(tmp_path, name="val_off.db", validate_output=False):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            mock.post(VLLM_URL).mock(
                return_value=httpx.Response(200, json=_upstream_completion(content="not json"))
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "qwen2.5-14b-private",
                    "messages": [{"role": "user", "content": "Extract Alice"}],
                    "response_format": {"type": "json_object"},
                },
            )
        assert resp.status_code == 200
        assert resp.json()["choices"][0]["message"]["content"] == "not json"


async def test_adp04_api_output_validation_skips_tool_calls_and_refusal_200(
    tmp_path: Path,
) -> None:
    """ADP-04: output validation skips tool_calls and refusal choices without raising 502."""
    async for client in _make_client(tmp_path, name="val_skip.db", validate_output=True):
        headers = await _seed_model_and_key(client)
        with respx.mock(assert_all_called=True) as mock:
            mock.post(VLLM_URL).mock(
                side_effect=[
                    httpx.Response(
                        200,
                        json=_upstream_completion(
                            content=None,
                            finish_reason="tool_calls",
                            tool_calls=[
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {"name": "lookup", "arguments": '{"id":1}'},
                                }
                            ],
                        ),
                    ),
                    httpx.Response(
                        200,
                        json=_upstream_completion(
                            content=None,
                            finish_reason="stop",
                            refusal="Cannot comply.",
                        ),
                    ),
                ]
            )
            r1 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "qwen2.5-14b-private",
                    "messages": [{"role": "user", "content": "Call tool"}],
                    "response_format": {"type": "json_object"},
                },
            )
            r2 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "qwen2.5-14b-private",
                    "messages": [{"role": "user", "content": "Refuse"}],
                    "response_format": {"type": "json_object"},
                },
            )
        assert r1.status_code == 200
        assert r1.json()["choices"][0]["finish_reason"] == "tool_calls"
        assert r2.status_code == 200
        assert r2.json()["choices"][0]["message"]["refusal"] == "Cannot comply."
