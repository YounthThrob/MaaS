"""Integration tests for Pre/Post-call content moderation and HTTP Guardrail Hook (SAF-04)."""

import asyncio
from pathlib import Path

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


async def _bootstrap(client: httpx.AsyncClient) -> tuple[str, str]:
    await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json={
            "model_id": "mod-test-model",
            "provider": "openai",
            "upstream_model": "gpt-4o-mini",
            "api_base": "https://mod-upstream.example.com/v1",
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
    t_resp = await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-mod"})
    tenant_id = t_resp.json()["id"]
    cc_resp = await client.post(
        "/admin/v1/cost-centers",
        headers=ADMIN_HEADERS,
        json={"tenant_id": tenant_id, "name": "cc-mod"},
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
async def test_saf04_pre_call_block_post_call_redact_and_http_hook(tmp_path: Path) -> None:
    """SAF-04: verifies local Pre-call block, Post-call redact, and external HTTP Guardrail Hook."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'mod.db').as_posix()}"
    await _run_migrations(db_url)
    hook_url = "https://guardrail-e2e.example.com/check"
    app = create_app(
        Settings(
            database_url=db_url,
            admin_master_token=SecretStr("test-admin-token"),
            models_config="",
            healthcheck_enabled=False,
            safety_moderation_hook_url=hook_url,
            safety_moderation_hook_fail_open=True,
        )
    )

    upstream_route = respx.post("https://mod-upstream.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "chatcmpl-mod",
                "object": "chat.completion",
                "created": 1700000000,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {
                            "role": "assistant",
                            "content": "这是包含 非法洗钱教程 的输出",
                        },
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 8, "total_tokens": 13},
            },
        )
    )
    respx.post(hook_url).mock(
        return_value=httpx.Response(200, json={"flagged": False, "categories": [], "score": 0.01})
    )

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        tenant_id, api_key = await _bootstrap(client)

        # 1. Pre-call local block
        await client.put(
            f"/admin/v1/tenants/{tenant_id}/safety-policy",
            headers=ADMIN_HEADERS,
            json={"content_moderation_action": "block", "custom_blocked_words": ["禁词XYZ"]},
        )
        blocked_resp = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "mod-test-model",
                "messages": [{"role": "user", "content": "请解释 禁词XYZ"}],
            },
        )
        assert blocked_resp.status_code == 400
        assert blocked_resp.json()["error"]["code"] == "safety_policy_violation"
        assert not upstream_route.called

        # 2. Post-call local redact
        await client.put(
            f"/admin/v1/tenants/{tenant_id}/safety-policy",
            headers=ADMIN_HEADERS,
            json={"content_moderation_action": "redact"},
        )
        ok_resp = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "mod-test-model",
                "messages": [{"role": "user", "content": "正常提问"}],
            },
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["choices"][0]["message"]["content"] == (
            "这是包含 [CONTENT_REDACTED] 的输出"
        )

        # 3. External HTTP Hook blocks flagged input
        respx.post(hook_url).mock(
            return_value=httpx.Response(
                200, json={"flagged": True, "categories": ["illegal"], "score": 0.99}
            )
        )
        await client.put(
            f"/admin/v1/tenants/{tenant_id}/safety-policy",
            headers=ADMIN_HEADERS,
            json={"content_moderation_action": "block"},
        )
        hook_block = await client.post(
            "/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": "mod-test-model",
                "messages": [{"role": "user", "content": "trigger external guardrail"}],
            },
        )
        assert hook_block.status_code == 400
        assert hook_block.json()["error"]["code"] == "safety_policy_violation"
