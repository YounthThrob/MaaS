"""End-to-end integration tests for compliance-aware smart routing (RTR-01~04)."""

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
ADMIN_TOKEN = "test-admin-token-routing"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
PRIVATE_URL = "http://127.0.0.1:8101/v1/chat/completions"
CLOUD_URL = "https://api.cloud.example/v1/chat/completions"


async def _make_client(
    tmp_path: Path,
    *,
    name: str = "routing.db",
    policy_groups: dict[str, dict[str, Any]] | None = None,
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
        key_hash_salt=SecretStr("routing-salt"),
        healthcheck_enabled=False,
        router_policy_groups=policy_groups or {},
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client


async def _seed_model(
    client: httpx.AsyncClient,
    *,
    model_id: str,
    api_base: str,
    compliance_level: str,
    deployment_type: str = "private_gpu",
    quality_tier: int = 4,
    context_window: int = 8192,
    tool_calling: bool = True,
    json_schema: bool = True,
    health_status: str = "active",
) -> None:
    resp = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": model_id,
            "provider": "vllm" if deployment_type == "private_gpu" else "openai_compatible",
            "upstream_model": model_id,
            "api_base": api_base,
            "context_window": context_window,
            "max_output_tokens": min(4096, context_window),
            "capabilities": {
                "chat": True,
                "streaming": True,
                "tool_calling": tool_calling,
                "json_schema": json_schema,
                "vision": False,
                "reasoning": False,
            },
            "quality_tier": quality_tier,
            "baseline_ttft_ms": 250,
            "deployment_region": "cn-local",
            "deployment_type": deployment_type,
            "compliance_level": compliance_level,
            "health_status": health_status,
        },
    )
    assert resp.status_code == 201


async def _seed_key(
    client: httpx.AsyncClient,
    *,
    allowed_models: list[str] | None = None,
    max_compliance_level: str = "L3_CONFIDENTIAL",
) -> dict[str, str]:
    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-rtr"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-rtr"},
        )
    ).json()
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": ten["id"],
                "cost_center_id": cc["id"],
                "allowed_models": allowed_models or ["*"],
                "max_compliance_level": max_compliance_level,
            },
        )
    ).json()
    return {"Authorization": f"Bearer {issued['api_key']}"}


def _completion_payload(model: str, content: str = "ok") -> dict[str, Any]:
    return {
        "id": "chatcmpl-rtr-1",
        "object": "chat.completion",
        "created": 1730000000,
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
    }


async def test_rtr02_api_invalid_route_header_400(tmp_path: Path) -> None:
    """RTR-02: invalid X-Maas-Compliance returns 400 invalid_route_header without upstream call."""
    async for client in _make_client(tmp_path, name="invalid_hdr.db"):
        headers = await _seed_key(client)
        resp = await client.post(
            "/v1/chat/completions",
            headers={**headers, "X-Maas-Compliance": "L9_SECRET"},
            json={"model": "auto", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert resp.status_code == 400
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        assert resp.json()["error"]["code"] == "invalid_route_header"


async def test_rtr01_api_explicit_compliance_violation_403(tmp_path: Path) -> None:
    """RTR-01: explicit L1_PUBLIC model with X-Maas-Compliance L3_CONFIDENTIAL returns 403."""
    async for client in _make_client(tmp_path, name="explicit_403.db"):
        await _seed_model(
            client,
            model_id="cloud-fast-model",
            api_base="https://api.cloud.example/v1",
            compliance_level="L1_PUBLIC",
            deployment_type="public_api",
        )
        headers = await _seed_key(client)

        resp = await client.post(
            "/v1/chat/completions",
            headers={**headers, "X-Maas-Compliance": "L3_CONFIDENTIAL"},
            json={"model": "cloud-fast-model", "messages": [{"role": "user", "content": "secret"}]},
        )
        assert resp.status_code == 403
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        assert resp.json()["error"]["code"] == "compliance_violation"


async def test_rtr03_api_auto_compliance_routes_to_private_gpu_200(tmp_path: Path) -> None:
    """RTR-03/04: model=auto with L3_CONFIDENTIAL excludes public cloud and selects private GPU."""
    async for client in _make_client(tmp_path, name="auto_l3.db"):
        await _seed_model(
            client,
            model_id="qwen-14b-private",
            api_base="http://127.0.0.1:8101/v1",
            compliance_level="L3_CONFIDENTIAL",
            deployment_type="private_gpu",
            quality_tier=4,
        )
        await _seed_model(
            client,
            model_id="cloud-fast-model",
            api_base="https://api.cloud.example/v1",
            compliance_level="L1_PUBLIC",
            deployment_type="public_api",
            quality_tier=5,
        )
        headers = await _seed_key(client)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(PRIVATE_URL).mock(
                return_value=httpx.Response(200, json=_completion_payload("qwen-14b-private"))
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers={
                    **headers,
                    "X-Maas-Compliance": "L3_CONFIDENTIAL",
                    "X-Maas-SLA": "low_cost",
                },
                json={"model": "auto", "messages": [{"role": "user", "content": "confidential"}]},
            )

        assert resp.status_code == 200
        assert resp.headers["X-Maas-Model-Used"] == "qwen-14b-private"
        assert resp.headers["X-Maas-Fallback-Used"] == "false"
        reason = json.loads(resp.headers["X-Maas-Route-Reason"])
        assert reason["strategy"] == "auto"
        assert reason["selected"] == "qwen-14b-private"
        assert reason["compliance"] == "L3_CONFIDENTIAL"
        assert reason["filtered_out"] == {"compliance": 1}


async def test_rtr03_api_auto_capability_and_context_filter_200(tmp_path: Path) -> None:
    """RTR-03: model=auto filters out models lacking json_schema or sufficient context_window."""
    async for client in _make_client(tmp_path, name="auto_cap.db"):
        await _seed_model(
            client,
            model_id="small-plain-model",
            api_base="https://api.cloud.example/v1",
            compliance_level="L1_PUBLIC",
            deployment_type="public_api",
            quality_tier=5,
            context_window=64,
            json_schema=False,
        )
        await _seed_model(
            client,
            model_id="qwen-14b-private",
            api_base="http://127.0.0.1:8101/v1",
            compliance_level="L3_CONFIDENTIAL",
            deployment_type="private_gpu",
            quality_tier=4,
            context_window=8192,
            json_schema=True,
        )
        headers = await _seed_key(client)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(PRIVATE_URL).mock(
                return_value=httpx.Response(
                    200, json=_completion_payload("qwen-14b-private", '{"ok":true}')
                )
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={
                    "model": "auto",
                    "messages": [{"role": "user", "content": "extract json"}],
                    "response_format": {"type": "json_object"},
                },
            )

        assert resp.status_code == 200
        assert resp.headers["X-Maas-Model-Used"] == "qwen-14b-private"


async def test_rtr03_api_auto_no_available_model_503(tmp_path: Path) -> None:
    """RTR-03: when all models are filtered out, returns 503 no_available_model."""
    async for client in _make_client(tmp_path, name="auto_503.db"):
        await _seed_model(
            client,
            model_id="cloud-fast-model",
            api_base="https://api.cloud.example/v1",
            compliance_level="L1_PUBLIC",
            deployment_type="public_api",
        )
        headers = await _seed_key(client)

        resp = await client.post(
            "/v1/chat/completions",
            headers={**headers, "X-Maas-Compliance": "L3_CONFIDENTIAL"},
            json={"model": "auto", "messages": [{"role": "user", "content": "secret"}]},
        )
        assert resp.status_code == 503
        assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
        assert resp.json()["error"]["code"] == "no_available_model"


async def test_rtr01_api_policy_group_routing_200(tmp_path: Path) -> None:
    """RTR-01: named policy group 'coding' routes using group compliance and scene defaults."""
    async for client in _make_client(
        tmp_path,
        name="policy_group.db",
        policy_groups={"coding": {"scene": "coding", "compliance": "L3_CONFIDENTIAL"}},
    ):
        await _seed_model(
            client,
            model_id="qwen-14b-private",
            api_base="http://127.0.0.1:8101/v1",
            compliance_level="L3_CONFIDENTIAL",
            deployment_type="private_gpu",
        )
        await _seed_model(
            client,
            model_id="cloud-fast-model",
            api_base="https://api.cloud.example/v1",
            compliance_level="L1_PUBLIC",
            deployment_type="public_api",
            quality_tier=5,
        )
        headers = await _seed_key(client)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(PRIVATE_URL).mock(
                return_value=httpx.Response(200, json=_completion_payload("qwen-14b-private"))
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "coding", "messages": [{"role": "user", "content": "write code"}]},
            )

        assert resp.status_code == 200
        assert resp.headers["X-Maas-Model-Used"] == "qwen-14b-private"
        reason = json.loads(resp.headers["X-Maas-Route-Reason"])
        assert reason["strategy"] == "policy:coding"
        assert reason["scene"] == "coding"
        assert reason["compliance"] == "L3_CONFIDENTIAL"


async def test_rtr04_api_streaming_auto_route_reason_header_200(tmp_path: Path) -> None:
    """RTR-04: SSE streaming with model=auto emits structured X-Maas-Route-Reason header."""
    async for client in _make_client(tmp_path, name="stream_auto.db"):
        await _seed_model(
            client,
            model_id="qwen-14b-private",
            api_base="http://127.0.0.1:8101/v1",
            compliance_level="L3_CONFIDENTIAL",
            deployment_type="private_gpu",
        )
        headers = await _seed_key(client)

        sse_body = (
            'data: {"id":"cmpl-1","object":"chat.completion.chunk","created":1730000000,'
            '"model":"qwen-14b-private","choices":[{"index":0,"delta":{"content":"Hi"}}]}\n\n'
            "data: [DONE]\n\n"
        )
        with respx.mock(assert_all_called=True) as mock:
            mock.post(PRIVATE_URL).mock(
                return_value=httpx.Response(
                    200,
                    content=sse_body.encode("utf-8"),
                    headers={"Content-Type": "text/event-stream"},
                )
            )
            resp = await client.post(
                "/v1/chat/completions",
                headers={
                    **headers,
                    "X-Maas-Compliance": "L3_CONFIDENTIAL",
                    "X-Maas-Scene": "coding",
                },
                json={
                    "model": "auto",
                    "stream": True,
                    "messages": [{"role": "user", "content": "hi"}],
                },
            )

        assert resp.status_code == 200
        assert resp.headers["X-Maas-Model-Used"] == "qwen-14b-private"
        reason = json.loads(resp.headers["X-Maas-Route-Reason"])
        assert reason["strategy"] == "auto"
        assert reason["scene"] == "coding"
        assert reason["compliance"] == "L3_CONFIDENTIAL"
        assert reason["fallback_chain"] == ["qwen-14b-private"]
