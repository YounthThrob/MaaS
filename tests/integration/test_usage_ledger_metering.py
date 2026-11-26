"""Integration tests for async bypass usage_ledger metering (BIL-01, BIL-02)."""

import asyncio
from collections.abc import AsyncIterator
from decimal import Decimal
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
from maas_gateway.modules.billing import BillingService

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_TOKEN = "test-admin-token-billing"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
UPSTREAM_URL = "http://127.0.0.1:8501/v1/chat/completions"


async def _make_app_client(
    tmp_path: Path,
    *,
    name: str = "billing.db",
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
        key_hash_salt=SecretStr("billing-salt"),
        healthcheck_enabled=False,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client


async def _seed_model_and_key(client: httpx.AsyncClient) -> tuple[str, dict[str, str]]:
    r_m = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": "priced-model",
            "provider": "vllm",
            "upstream_model": "priced-model",
            "api_base": "http://127.0.0.1:8501/v1",
            "context_window": 8192,
            "max_output_tokens": 4096,
            "capabilities": {"chat": True, "streaming": True},
            "quality_tier": 4,
            "baseline_ttft_ms": 200,
            "input_price_per_1m": "10.00",
            "output_price_per_1m": "20.00",
            "currency": "CNY",
            "deployment_region": "cn-local",
            "deployment_type": "private_gpu",
            "compliance_level": "L3_CONFIDENTIAL",
        },
    )
    assert r_m.status_code == 201

    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-bil"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-bil"},
        )
    ).json()
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": ten["id"],
                "cost_center_id": cc["id"],
                "allowed_models": ["priced-model"],
                "max_compliance_level": "L3_CONFIDENTIAL",
            },
        )
    ).json()
    return str(ten["id"]), {"Authorization": f"Bearer {issued['api_key']}"}


def _ok_body() -> dict[str, Any]:
    return {
        "id": "chatcmpl-bil-1",
        "object": "chat.completion",
        "created": 1730000000,
        "model": "priced-model",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "hi"}, "finish_reason": "stop"}
        ],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 500, "total_tokens": 1500},
    }


async def test_bil01_non_streaming_records_exact_ledger(tmp_path: Path) -> None:
    """BIL-01: completed non-streaming chat writes exact Decimal usage_ledger row asynchronously."""
    async for app, client in _make_app_client(tmp_path, name="exact_ledger.db"):
        tenant_id, headers = await _seed_model_and_key(client)
        billing = cast(BillingService, app.state.billing_service)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "priced-model", "messages": [{"role": "user", "content": "hello"}]},
            )
        assert resp.status_code == 200
        await billing.flush()

        entries = await billing.list_tenant_ledger(tenant_id)
        assert len(entries) == 1
        entry = entries[0]
        assert entry.id.startswith("led_")
        assert entry.trace_id == resp.headers["X-Maas-Trace-Id"]
        assert entry.model_id == "priced-model"
        assert entry.prompt_tokens == 1000
        assert entry.completion_tokens == 500
        assert entry.total_tokens == 1500
        assert entry.input_cost == Decimal("0.01000000")
        assert entry.output_cost == Decimal("0.01000000")
        assert entry.total_cost == Decimal("0.02000000")
        assert entry.currency == "CNY"
        assert entry.is_estimated is False


async def test_bil02_streaming_missing_usage_records_estimated_ledger(tmp_path: Path) -> None:
    """BIL-02: streaming response without upstream usage records estimated tokens & cost."""
    async for app, client in _make_app_client(tmp_path, name="est_ledger.db"):
        tenant_id, headers = await _seed_model_and_key(client)
        billing = cast(BillingService, app.state.billing_service)

        sse_body = (
            'data: {"id":"cmpl-1","object":"chat.completion.chunk","created":1730000000,'
            '"model":"priced-model","choices":[{"index":0,"delta":{"content":"Hello world!"}}]}\n\n'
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
                    "model": "priced-model",
                    "stream": True,
                    "messages": [{"role": "user", "content": "Count tokens please"}],
                },
            )
        assert resp.status_code == 200
        await billing.flush()

        entries = await billing.list_tenant_ledger(tenant_id)
        assert len(entries) == 1
        entry = entries[0]
        assert entry.is_estimated is True
        assert entry.prompt_tokens > 0
        assert entry.completion_tokens > 0
        assert entry.total_tokens == entry.prompt_tokens + entry.completion_tokens
        assert entry.total_cost == entry.input_cost + entry.output_cost


async def test_bil01_billing_db_error_does_not_fail_chat_request(tmp_path: Path) -> None:
    """BIL-01: database write failure in background billing worker never affects main response."""
    async for app, client in _make_app_client(tmp_path, name="db_err_ledger.db"):
        _tenant_id, headers = await _seed_model_and_key(client)
        billing = cast(BillingService, app.state.billing_service)

        async def _broken_insert(_entry: Any) -> Any:
            raise RuntimeError("simulated database outage")

        billing._repo.insert_ledger = _broken_insert  # type: ignore[method-assign]

        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "priced-model", "messages": [{"role": "user", "content": "hello"}]},
            )
        assert resp.status_code == 200
        await billing.flush()
