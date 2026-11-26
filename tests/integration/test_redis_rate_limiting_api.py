"""Integration tests for Redis rate limiter backend selection and 429 enforcement (GW-04)."""

import asyncio
from pathlib import Path
from unittest.mock import patch

import fakeredis.aioredis
import httpx
import pytest
import respx
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app
from maas_gateway.modules.gateway import (
    InMemorySlidingWindowRateLimiter,
    RedisSlidingWindowRateLimiter,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_HEADERS = {"Authorization": "Bearer test-admin-token"}


async def _run_migrations(db_url: str) -> None:
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")


@pytest.mark.asyncio
async def test_gw04_auto_backend_falls_back_to_memory_when_redis_url_empty(tmp_path: Path) -> None:
    """GW-04: MAAS_RATE_LIMIT_BACKEND=auto with empty redis_url selects in-memory limiter."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'rl_auto.db').as_posix()}"
    await _run_migrations(db_url)
    app = create_app(
        Settings(
            database_url=db_url,
            redis_url="",
            rate_limit_backend="auto",
            admin_master_token=SecretStr("test-admin-token"),
            models_config="",
            healthcheck_enabled=False,
        )
    )
    async with app.router.lifespan_context(app):
        assert isinstance(app.state.rate_limiter, InMemorySlidingWindowRateLimiter)
        assert app.state.redis_client is None


@pytest.mark.asyncio
@respx.mock
async def test_gw04_redis_backend_enforces_429_with_retry_after_e2e(tmp_path: Path) -> None:
    """GW-04: Redis backend enforces virtual key RPM limit across chat requests with 429."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'rl_redis.db').as_posix()}"
    await _run_migrations(db_url)
    fake_redis = fakeredis.aioredis.FakeRedis(decode_responses=True)

    app = create_app(
        Settings(
            database_url=db_url,
            redis_url="redis://localhost:6379/0",
            rate_limit_backend="redis",
            admin_master_token=SecretStr("test-admin-token"),
            models_config="",
            healthcheck_enabled=False,
        )
    )
    respx.post("https://rl-upstream.example.com/v1/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "chatcmpl-rl",
                "object": "chat.completion",
                "created": 1700000000,
                "model": "gpt-4o-mini",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "ok"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
            },
        )
    )

    with patch("maas_gateway.main.create_redis_client", return_value=fake_redis):
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            assert isinstance(app.state.rate_limiter, RedisSlidingWindowRateLimiter)
            await client.post(
                "/admin/v1/models",
                headers=ADMIN_HEADERS,
                json={
                    "model_id": "rl-model",
                    "provider": "openai",
                    "upstream_model": "gpt-4o-mini",
                    "api_base": "https://rl-upstream.example.com/v1",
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
            t_resp = await client.post(
                "/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": "t-rl"}
            )
            tenant_id = t_resp.json()["id"]
            cc_resp = await client.post(
                "/admin/v1/cost-centers",
                headers=ADMIN_HEADERS,
                json={"tenant_id": tenant_id, "name": "cc-rl"},
            )
            k_resp = await client.post(
                "/admin/v1/keys",
                headers=ADMIN_HEADERS,
                json={
                    "tenant_id": tenant_id,
                    "cost_center_id": cc_resp.json()["id"],
                    "allowed_models": ["*"],
                    "rpm_limit": 2,
                },
            )
            api_key = k_resp.json()["api_key"]
            req_body = {"model": "rl-model", "messages": [{"role": "user", "content": "hi"}]}

            r1 = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=req_body,
            )
            r2 = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=req_body,
            )
            r3 = await client.post(
                "/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json=req_body,
            )
            assert r1.status_code == 200
            assert r2.status_code == 200
            assert r3.status_code == 429
            assert int(r3.headers["Retry-After"]) >= 1
