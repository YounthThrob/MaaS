"""End-to-end integration tests for cost center and virtual key hard budget limits (BIL-03)."""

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
from maas_gateway.modules.billing import BillingService

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_TOKEN = "test-admin-token-budget"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
UPSTREAM_URL = "http://127.0.0.1:8601/v1/chat/completions"


async def _make_app_client(
    tmp_path: Path,
    *,
    name: str = "budget.db",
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
        key_hash_salt=SecretStr("budget-salt"),
        healthcheck_enabled=False,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client


async def _seed_model(client: httpx.AsyncClient) -> None:
    # Pricing: 100.00 / 1M input + 100.00 / 1M output -> 1000 tokens = 0.10 CNY
    r = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": "budget-model",
            "provider": "vllm",
            "upstream_model": "budget-model",
            "api_base": "http://127.0.0.1:8601/v1",
            "context_window": 8192,
            "max_output_tokens": 4096,
            "capabilities": {"chat": True, "streaming": True},
            "quality_tier": 4,
            "baseline_ttft_ms": 200,
            "input_price_per_1m": "100.00",
            "output_price_per_1m": "100.00",
            "currency": "CNY",
            "deployment_region": "cn-local",
            "deployment_type": "private_gpu",
            "compliance_level": "L3_CONFIDENTIAL",
        },
    )
    assert r.status_code == 201


async def _seed_key(
    client: httpx.AsyncClient,
    *,
    cc_budget: str | None = None,
    cc_limit_action: str = "hard_limit",
    key_budget: str | None = None,
    key_budget_action: str = "hard_limit",
) -> dict[str, str]:
    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-bgt"})
    ).json()
    cc_payload: dict[str, Any] = {
        "tenant_id": ten["id"],
        "name": "cc-bgt",
        "limit_action": cc_limit_action,
    }
    if cc_budget is not None:
        cc_payload["monthly_budget"] = cc_budget
    cc = (
        await client.post("/admin/v1/cost-centers", headers=ADMIN_HEADERS, json=cc_payload)
    ).json()

    key_payload: dict[str, Any] = {
        "tenant_id": ten["id"],
        "cost_center_id": cc["id"],
        "allowed_models": ["budget-model"],
        "max_compliance_level": "L3_CONFIDENTIAL",
        "budget_action": key_budget_action,
    }
    if key_budget is not None:
        key_payload["key_budget"] = key_budget
    issued = (await client.post("/admin/v1/keys", headers=ADMIN_HEADERS, json=key_payload)).json()
    return {"Authorization": f"Bearer {issued['api_key']}"}


def _ok_body(*, prompt_tokens: int = 500, completion_tokens: int = 500) -> dict[str, Any]:
    return {
        "id": "chatcmpl-bgt-1",
        "object": "chat.completion",
        "created": 1730000000,
        "model": "budget-model",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


async def test_bil03_cost_center_hard_limit_blocks_next_request_with_402(tmp_path: Path) -> None:
    """BIL-03/GW-05: in-flight request completes and records ledger; next request gets 402."""
    async for app, client in _make_app_client(tmp_path, name="cc_hard.db"):
        await _seed_model(client)
        headers = await _seed_key(client, cc_budget="0.08", cc_limit_action="hard_limit")
        billing = cast(BillingService, app.state.billing_service)

        with respx.mock(assert_all_called=False) as mock:
            route = mock.post(UPSTREAM_URL).mock(
                return_value=httpx.Response(
                    200, json=_ok_body(prompt_tokens=500, completion_tokens=500)
                )
            )
            # 1st request: spend starts at 0.00 < 0.08 -> allowed, costs 0.10 -> total 0.10 >= 0.08
            r1 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "budget-model", "messages": [{"role": "user", "content": "first"}]},
            )
            assert r1.status_code == 200
            await billing.flush()

            # 2nd request: blocked at pre-check with HTTP 402 without calling upstream
            r2 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "budget-model", "messages": [{"role": "user", "content": "second"}]},
            )
            assert r2.status_code == 402
            assert r2.json()["error"]["type"] == "budget_exceeded_error"
            assert r2.json()["error"]["code"] == "budget_exceeded"
            assert route.call_count == 1


async def test_bil03_alert_only_does_not_block(tmp_path: Path) -> None:
    """BIL-03: cost center with limit_action='alert_only' allows requests even when over budget."""
    async for app, client in _make_app_client(tmp_path, name="cc_alert_only.db"):
        await _seed_model(client)
        headers = await _seed_key(client, cc_budget="0.05", cc_limit_action="alert_only")
        billing = cast(BillingService, app.state.billing_service)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
            r1 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "budget-model", "messages": [{"role": "user", "content": "1"}]},
            )
            await billing.flush()
            r2 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "budget-model", "messages": [{"role": "user", "content": "2"}]},
            )
        assert r1.status_code == 200
        assert r2.status_code == 200


async def test_bil03_virtual_key_hard_limit_returns_402(tmp_path: Path) -> None:
    """BIL-03: virtual key with key_budget hard_limit returns 402 even when cost center has room."""
    async for app, client in _make_app_client(tmp_path, name="key_hard.db"):
        await _seed_model(client)
        headers = await _seed_key(
            client,
            cc_budget="100.00",
            cc_limit_action="hard_limit",
            key_budget="0.05",
            key_budget_action="hard_limit",
        )
        billing = cast(BillingService, app.state.billing_service)

        with respx.mock(assert_all_called=False) as mock:
            route = mock.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body()))
            r1 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "budget-model", "messages": [{"role": "user", "content": "1"}]},
            )
            assert r1.status_code == 200
            await billing.flush()

            r2 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "budget-model", "messages": [{"role": "user", "content": "2"}]},
            )
            assert r2.status_code == 402
            assert r2.json()["error"]["code"] == "budget_exceeded"
            assert route.call_count == 1
