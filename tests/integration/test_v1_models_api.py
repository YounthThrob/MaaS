"""End-to-end integration tests for data-plane virtual key auth and GET /v1/models (GW-02/03)."""

import asyncio
import json
import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-token-v1-models"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


class _MutableClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


@pytest.fixture
async def env(
    tmp_path: Path,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, _MutableClock]]:
    """Provide app, AsyncClient, and injectable clock backed by isolated migrated SQLite."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'v1_models.db').as_posix()}"
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    clock = _MutableClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        database_url=db_url,
        models_config="",
        admin_master_token=SecretStr(ADMIN_TOKEN),
        key_hash_salt=SecretStr("v1-models-salt"),
        auth_cache_ttl_seconds=60,
        auth_cache_max_size=100,
    )
    app = create_app(settings=settings, clock=clock)
    async with app.router.lifespan_context(app):
        assert app.state.gateway_service._auth_cache is app.state.auth_cache
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield app, ac, clock


async def _register_model(
    client: httpx.AsyncClient,
    model_id: str,
    **overrides: Any,  # Any: test model overrides
) -> None:
    payload: dict[str, Any] = {
        "model_id": model_id,
        "provider": "vllm",
        "upstream_model": f"upstream-{model_id}",
        "api_base": "http://127.0.0.1:8000/v1",
        "api_key_ref": "VLLM_LOCAL_API_KEY",
        "context_window": 8192,
        "max_output_tokens": 4096,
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


async def _issue_key(
    client: httpx.AsyncClient,
    *,
    allowed_models: list[str] | None = None,
    max_compliance_level: str = "L3_CONFIDENTIAL",
    tenant_status: str = "active",
    expires_at: str | None = None,
) -> tuple[str, str, str]:
    ten = (
        await client.post(
            "/admin/v1/tenants",
            headers=ADMIN_HEADERS,
            json={"name": "biz-team", "status": tenant_status},
        )
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": "cc-biz"},
        )
    ).json()
    key_payload: dict[str, Any] = {
        "tenant_id": ten["id"],
        "cost_center_id": cc["id"],
        "allowed_models": allowed_models if allowed_models is not None else ["*"],
        "max_compliance_level": max_compliance_level,
    }
    if expires_at is not None:
        key_payload["expires_at"] = expires_at
    issued = (await client.post("/admin/v1/keys", headers=ADMIN_HEADERS, json=key_payload)).json()
    return str(ten["id"]), str(issued["id"]), str(issued["api_key"])


async def test_gw02_valid_virtual_key_authenticates_and_binds_log_context(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GW-02: Valid virtual key passes auth, echoes trace header, and binds tenant_id/key_id."""
    _, client, _ = env
    await _register_model(client, "qwen-14b-private")
    tenant_id, key_id, api_key = await _issue_key(client, allowed_models=["qwen-14b-private"])
    capsys.readouterr()

    resp = await client.get("/v1/models", headers={"Authorization": f"Bearer {api_key}"})
    assert resp.status_code == 200
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])

    logs = capsys.readouterr().out
    assert api_key not in logs
    events = [json.loads(line) for line in logs.strip().splitlines() if line.strip()]
    listed = [e for e in events if e.get("event") == "v1_models_listed"]
    assert listed
    assert listed[-1]["tenant_id"] == tenant_id
    assert listed[-1]["key_id"] == key_id


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Basic abc"}, {"Authorization": "Bearer "}],
)
async def test_gw02_missing_or_malformed_auth_header_returns_401(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
    headers: dict[str, str],
) -> None:
    """GW-02: Missing or malformed Authorization header returns 401 invalid_api_key."""
    _, client, _ = env
    resp = await client.get("/v1/models", headers=headers)
    assert resp.status_code == 401
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
    assert resp.json()["error"]["type"] == "authentication_error"
    assert resp.json()["error"]["code"] == "invalid_api_key"


async def test_gw02_unknown_virtual_key_returns_401_without_plaintext_leak(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """GW-02: Unknown virtual key returns 401 and never leaks plaintext in response or logs."""
    _, client, _ = env
    unknown = "sk-maas-invalid000000000000000000000000"
    resp = await client.get("/v1/models", headers={"Authorization": f"Bearer {unknown}"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_api_key"
    assert unknown not in resp.text
    assert unknown not in capsys.readouterr().out


async def test_gw03_revoked_virtual_key_invalidates_cache_immediately(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
) -> None:
    """GW-03: Revoking a cached virtual key immediately causes subsequent /v1/models to 401."""
    _, client, _ = env
    await _register_model(client, "qwen-14b-private")
    _, key_id, api_key = await _issue_key(client)
    auth_hdr = {"Authorization": f"Bearer {api_key}"}

    r1 = await client.get("/v1/models", headers=auth_hdr)
    assert r1.status_code == 200

    rev = await client.post(f"/admin/v1/keys/{key_id}/revoke", headers=ADMIN_HEADERS)
    assert rev.status_code == 200

    r2 = await client.get("/v1/models", headers=auth_hdr)
    assert r2.status_code == 401
    assert r2.json()["error"]["code"] == "invalid_api_key"
    assert HEX32_PATTERN.match(r2.headers["X-Maas-Trace-Id"])


async def test_gw03_expired_virtual_key_returns_401(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
) -> None:
    """GW-03: Virtual key whose expires_at <= now is rejected with 401 even if cached."""
    _, client, clock = env
    exp = (clock.now() + timedelta(seconds=15)).isoformat()
    _, _, api_key = await _issue_key(client, expires_at=exp)
    auth_hdr = {"Authorization": f"Bearer {api_key}"}

    assert (await client.get("/v1/models", headers=auth_hdr)).status_code == 200

    clock.current = clock.now() + timedelta(seconds=15)
    resp = await client.get("/v1/models", headers=auth_hdr)
    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "authentication_error"
    assert resp.json()["error"]["code"] == "invalid_api_key"


async def test_gw03_inactive_tenant_virtual_key_returns_401(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
) -> None:
    """GW-03: Active key belonging to a disabled tenant is rejected with 401."""
    _, client, _ = env
    _, _, api_key = await _issue_key(client, tenant_status="disabled")
    resp = await client.get("/v1/models", headers={"Authorization": f"Bearer {api_key}"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_api_key"


async def test_reg_s1_list_models_returns_openai_format_without_internal_fields(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
) -> None:
    """REG S1: GET /v1/models returns OpenAI format and omits api_base/api_key_ref/upstream."""
    _, client, _ = env
    await _register_model(client, "qwen-14b-private")
    _, _, api_key = await _issue_key(
        client,
        allowed_models=["qwen-14b-private"],
        max_compliance_level="L3_CONFIDENTIAL",
    )

    resp = await client.get("/v1/models", headers={"Authorization": f"Bearer {api_key}"})
    assert resp.status_code == 200
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
    body = resp.json()
    assert body["object"] == "list"
    assert len(body["data"]) == 1
    item = body["data"][0]
    assert set(item.keys()) == {"id", "object", "created", "owned_by"}
    assert item["id"] == "qwen-14b-private"
    assert item["object"] == "model"
    assert item["owned_by"] == "vllm"
    assert isinstance(item["created"], int)
    for forbidden in ("api_base", "api_key_ref", "upstream_model"):
        assert forbidden not in resp.text


async def test_reg_s1_list_models_returns_empty_list_when_none_accessible(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
) -> None:
    """REG S1: Return {"object": "list", "data": []} when no authorized model is active."""
    _, client, _ = env
    await _register_model(client, "disabled-model", health_status="disabled")
    _, _, api_key = await _issue_key(client, allowed_models=["disabled-model"])

    resp = await client.get("/v1/models", headers={"Authorization": f"Bearer {api_key}"})
    assert resp.status_code == 200
    assert resp.json() == {"object": "list", "data": []}
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])


async def test_gw03_reg_s1_list_models_excludes_unauthorized_disabled_and_degraded(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
) -> None:
    """GW-03/REG S1: Exclude unauthorized, disabled, and degraded models from GET /v1/models."""
    _, client, _ = env
    await _register_model(client, "qwen-14b-private", health_status="active")
    await _register_model(
        client,
        "deepseek-r1",
        provider="deepseek",
        deployment_type="public_api",
        compliance_level="L1_PUBLIC",
        health_status="active",
    )
    await _register_model(client, "legacy-model", health_status="disabled")
    await _register_model(client, "down-model", health_status="degraded")

    _, _, api_key = await _issue_key(
        client,
        allowed_models=["qwen-14b-private", "legacy-model", "down-model"],
        max_compliance_level="L3_CONFIDENTIAL",
    )

    resp = await client.get("/v1/models", headers={"Authorization": f"Bearer {api_key}"})
    assert resp.status_code == 200
    assert [m["id"] for m in resp.json()["data"]] == ["qwen-14b-private"]


async def test_gw03_list_models_wildcard_and_max_compliance_level_filtering(
    env: tuple[FastAPI, httpx.AsyncClient, _MutableClock],
) -> None:
    """GW-03: Wildcard '*' with max_compliance_level=L2_INTERNAL excludes L3 models."""
    _, client, _ = env
    await _register_model(
        client,
        "public-fast",
        provider="openai",
        deployment_type="public_api",
        compliance_level="L1_PUBLIC",
    )
    await _register_model(
        client,
        "internal-chat",
        provider="vllm",
        deployment_type="private_gpu",
        compliance_level="L2_INTERNAL",
    )
    await _register_model(
        client,
        "qwen-14b-private",
        provider="vllm",
        deployment_type="private_gpu",
        compliance_level="L3_CONFIDENTIAL",
    )

    _, _, api_key = await _issue_key(
        client,
        allowed_models=["*"],
        max_compliance_level="L2_INTERNAL",
    )

    resp = await client.get("/v1/models", headers={"Authorization": f"Bearer {api_key}"})
    assert resp.status_code == 200
    assert [m["id"] for m in resp.json()["data"]] == ["internal-chat", "public-fast"]
