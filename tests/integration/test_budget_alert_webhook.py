"""Integration tests for deduplicated budget threshold webhook alerts (BIL-03)."""

import asyncio
import json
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
ADMIN_TOKEN = "test-admin-token-alerts"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
UPSTREAM_URL = "http://127.0.0.1:8701/v1/chat/completions"
WEBHOOK_URL = "https://hooks.example.com/budget-alerts"


async def _make_app_client(
    tmp_path: Path,
    *,
    name: str = "alerts.db",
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
        key_hash_salt=SecretStr("alerts-salt"),
        healthcheck_enabled=False,
        billing_alert_webhook_url=WEBHOOK_URL,
        billing_alert_thresholds=[80, 95, 100],
        billing_alert_timeout_seconds=2.0,
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client


async def _seed_model_and_key(
    client: httpx.AsyncClient,
    *,
    cc_budget: str = "1.00",
    limit_action: str = "alert_only",
) -> tuple[str, dict[str, str]]:
    # Pricing: 100.00 / 1M -> 1000 tokens = 0.10 CNY
    r_m = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": "alert-model",
            "provider": "vllm",
            "upstream_model": "alert-model",
            "api_base": "http://127.0.0.1:8701/v1",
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
    assert r_m.status_code == 201

    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-alt"})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": ten["id"],
                "name": "cc-alt",
                "monthly_budget": cc_budget,
                "limit_action": limit_action,
            },
        )
    ).json()
    issued = (
        await client.post(
            "/admin/v1/keys",
            headers=ADMIN_HEADERS,
            json={
                "tenant_id": ten["id"],
                "cost_center_id": cc["id"],
                "allowed_models": ["alert-model"],
                "max_compliance_level": "L3_CONFIDENTIAL",
            },
        )
    ).json()
    return str(cc["id"]), {"Authorization": f"Bearer {issued['api_key']}"}


def _ok_body(tokens_each: int) -> dict[str, Any]:
    return {
        "id": "chatcmpl-alt-1",
        "object": "chat.completion",
        "created": 1730000000,
        "model": "alert-model",
        "choices": [
            {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}
        ],
        "usage": {
            "prompt_tokens": tokens_each,
            "completion_tokens": tokens_each,
            "total_tokens": tokens_each * 2,
        },
    }


async def test_bil03_soft_threshold_80_sends_once_and_deduplicates(tmp_path: Path) -> None:
    """BIL-03: crossing 80% fires webhook once and deduplicates subsequent charges."""
    async for app, client in _make_app_client(tmp_path, name="soft_80.db"):
        cc_id, headers = await _seed_model_and_key(client, cc_budget="1.00")
        billing = cast(BillingService, app.state.billing_service)

        with respx.mock(assert_all_called=True) as mock:
            # 1st call: 4100+4100=8200 tokens -> 0.82 CNY (82%); 2nd call: +0.03 -> 0.85 CNY (85%)
            mock.post(UPSTREAM_URL).mock(
                side_effect=[
                    httpx.Response(200, json=_ok_body(4100)),
                    httpx.Response(200, json=_ok_body(150)),
                ]
            )
            hook = mock.post(WEBHOOK_URL).mock(return_value=httpx.Response(200, json={"ok": True}))

            r1 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "alert-model", "messages": [{"role": "user", "content": "1"}]},
            )
            assert r1.status_code == 200
            await billing.flush()

            r2 = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "alert-model", "messages": [{"role": "user", "content": "2"}]},
            )
            assert r2.status_code == 200
            await billing.flush()

        assert hook.call_count == 1
        sent_payload = json.loads(hook.calls[0].request.content)
        assert sent_payload["threshold_pct"] == 80
        assert sent_payload["cost_center_id"] == cc_id

        alerts = await billing.list_cost_center_alerts(cc_id)
        assert len(alerts) == 1
        assert alerts[0].id.startswith("alt_")
        assert alerts[0].threshold_pct == 80
        assert alerts[0].delivery_status == "sent"


async def test_bil03_hard_threshold_100_webhook_failure_does_not_affect_request(
    tmp_path: Path,
) -> None:
    """BIL-03: webhook 500 failure records delivery_status='failed' without impacting HTTP 200."""
    async for app, client in _make_app_client(tmp_path, name="hard_100_fail.db"):
        cc_id, headers = await _seed_model_and_key(
            client, cc_budget="1.00", limit_action="hard_limit"
        )
        billing = cast(BillingService, app.state.billing_service)

        with respx.mock(assert_all_called=True) as mock:
            # 5100+5100=10200 tokens -> 1.02 CNY (102%)
            mock.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body(5100)))
            mock.post(WEBHOOK_URL).mock(return_value=httpx.Response(500, text="webhook down"))

            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "alert-model", "messages": [{"role": "user", "content": "big"}]},
            )
            assert resp.status_code == 200
            await billing.flush()

        alerts = await billing.list_cost_center_alerts(cc_id)
        by_pct = {a.threshold_pct: a for a in alerts}
        assert 100 in by_pct
        assert by_pct[100].delivery_status == "failed"


async def test_bil03_multiple_thresholds_crossed_in_one_charge(tmp_path: Path) -> None:
    """BIL-03: a single large charge crossing 80%, 95%, and 100% triggers all 3 alerts once."""
    async for app, client in _make_app_client(tmp_path, name="multi_thresh.db"):
        cc_id, headers = await _seed_model_and_key(client, cc_budget="1.00")
        billing = cast(BillingService, app.state.billing_service)

        with respx.mock(assert_all_called=True) as mock:
            mock.post(UPSTREAM_URL).mock(return_value=httpx.Response(200, json=_ok_body(5500)))
            hook = mock.post(WEBHOOK_URL).mock(return_value=httpx.Response(200))

            resp = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "alert-model", "messages": [{"role": "user", "content": "huge"}]},
            )
            assert resp.status_code == 200
            await billing.flush()

        assert hook.call_count == 3
        alerts = await billing.list_cost_center_alerts(cc_id)
        assert [a.threshold_pct for a in alerts] == [80, 95, 100]
        assert all(a.delivery_status == "sent" for a in alerts)
