"""End-to-end integration tests for virtual key RPM/TPM sliding window rate limiting (GW-04)."""

import asyncio
import re
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-token-rl"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}
VLLM_URL = "http://127.0.0.1:8000/v1/chat/completions"


class _FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


def _ok_resp(*, total_tokens: int | None = 10, content: str = "ok") -> dict[str, Any]:  # Any
    body: dict[str, Any] = {
        "id": "chatcmpl-rl-1",
        "object": "chat.completion",
        "created": 1700000300,
        "model": "Qwen2.5-14B-Instruct-AWQ",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }
    if total_tokens is not None:
        body["usage"] = {
            "prompt_tokens": max(1, total_tokens // 2),
            "completion_tokens": max(0, total_tokens - max(1, total_tokens // 2)),
            "total_tokens": total_tokens,
        }
    return body


@pytest.fixture
async def rl_env(tmp_path: Path) -> AsyncIterator[tuple[httpx.AsyncClient, _FakeClock]]:
    """Provide an isolated migrated gateway client with injectable FakeClock and registered vLLM."""
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'rate_limit.db').as_posix()}"
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    clock = _FakeClock(datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc))
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        database_url=db_url,
        models_config="",
        admin_master_token=SecretStr(ADMIN_TOKEN),
        key_hash_salt=SecretStr("rate-limit-salt"),
    )
    app = create_app(settings=settings, clock=clock)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            r = await client.post(
                "/admin/v1/models",
                headers=ADMIN_HEADERS,
                json={
                    "model_id": "qwen-14b-private",
                    "provider": "vllm",
                    "upstream_model": "Qwen2.5-14B-Instruct-AWQ",
                    "api_base": "http://127.0.0.1:8000/v1",
                    "context_window": 8192,
                    "max_output_tokens": 4096,
                    "quality_tier": 4,
                    "baseline_ttft_ms": 350,
                    "deployment_region": "cn-xinjiang-private",
                    "deployment_type": "private_gpu",
                    "compliance_level": "L3_CONFIDENTIAL",
                },
            )
            assert r.status_code == 201
            yield client, clock


async def _issue_key(
    client: httpx.AsyncClient,
    *,
    tenant_name: str = "t-rl",
    rpm_limit: int | None = None,
    tpm_limit: int | None = None,
) -> dict[str, str]:
    ten = (
        await client.post("/admin/v1/tenants", headers=ADMIN_HEADERS, json={"name": tenant_name})
    ).json()
    cc = (
        await client.post(
            "/admin/v1/cost-centers",
            headers=ADMIN_HEADERS,
            json={"tenant_id": ten["id"], "name": f"cc-{tenant_name}"},
        )
    ).json()
    payload: dict[str, Any] = {
        "tenant_id": ten["id"],
        "cost_center_id": cc["id"],
        "allowed_models": ["*"],
    }
    if rpm_limit is not None:
        payload["rpm_limit"] = rpm_limit
    if tpm_limit is not None:
        payload["tpm_limit"] = tpm_limit
    issued = (await client.post("/admin/v1/keys", headers=ADMIN_HEADERS, json=payload)).json()
    return {"Authorization": f"Bearer {issued['api_key']}"}


async def test_gw04_rpm_limit_exceeded_returns_429_with_retry_after(
    rl_env: tuple[httpx.AsyncClient, _FakeClock],
) -> None:
    """GW-04: 11th request within 60s on rpm_limit=10 returns 429 + Retry-After, no upstream."""
    client, _ = rl_env
    headers = await _issue_key(client, rpm_limit=10)

    with respx.mock as router:
        route = router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=_ok_resp()))
        for _ in range(10):
            r = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
            )
            assert r.status_code == 200

        blocked = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert route.call_count == 10

    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert HEX32_PATTERN.match(blocked.headers["X-Maas-Trace-Id"])
    assert blocked.json()["error"]["type"] == "rate_limit_error"
    assert blocked.json()["error"]["code"] == "rate_limit_exceeded"


async def test_gw04_rpm_window_recovers_after_60s(
    rl_env: tuple[httpx.AsyncClient, _FakeClock],
) -> None:
    """GW-04: After 60s window expires, RPM quota automatically recovers and returns 200."""
    client, clock = rl_env
    headers = await _issue_key(client, rpm_limit=2)

    with respx.mock as router:
        router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=_ok_resp()))
        r1 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "1"}]},
        )
        assert r1.status_code == 200

        clock.advance(10)
        r2 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "2"}]},
        )
        assert r2.status_code == 200

        clock.advance(10)  # t=20s
        r3 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "3"}]},
        )
        assert r3.status_code == 429

        clock.advance(41)  # t=61s
        r4 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "4"}]},
        )
        assert r4.status_code == 200


async def test_gw04_tpm_limit_exceeded_after_actual_usage(
    rl_env: tuple[httpx.AsyncClient, _FakeClock],
) -> None:
    """GW-04: Actual usage.total_tokens=95 causes next request (>5 est tokens) to 429."""
    client, _ = rl_env
    headers = await _issue_key(client, tpm_limit=100)

    with respx.mock as router:
        route = router.post(VLLM_URL).mock(
            return_value=httpx.Response(200, json=_ok_resp(total_tokens=95))
        )
        r1 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
        )
        assert r1.status_code == 200

        # 40 ASCII chars => 10 estimated tokens => 95 + 10 > 100
        r2 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "a" * 40}],
            },
        )
        assert route.call_count == 1

    assert r2.status_code == 429
    assert int(r2.headers["Retry-After"]) >= 1
    assert r2.json()["error"]["code"] == "rate_limit_exceeded"


async def test_gw04_tpm_single_request_estimate_exceeds_limit(
    rl_env: tuple[httpx.AsyncClient, _FakeClock],
) -> None:
    """GW-04: Single prompt estimated > tpm_limit=50 is rejected with 429 without upstream call."""
    client, _ = rl_env
    headers = await _issue_key(client, tpm_limit=50)

    with respx.mock(assert_all_called=False) as router:
        route = router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=_ok_resp()))
        resp = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "x" * 240}],  # ~60 tokens
            },
        )
        assert not route.called

    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1
    assert resp.json()["error"]["code"] == "rate_limit_exceeded"


async def test_gw04_tpm_fallback_heuristic_when_usage_missing(
    rl_env: tuple[httpx.AsyncClient, _FakeClock],
) -> None:
    """GW-04: When upstream omits usage, heuristic token count fills TPM window and triggers 429."""
    client, _ = rl_env
    headers = await _issue_key(client, tpm_limit=80)

    with respx.mock as router:
        # Output has 240 ASCII chars (~60 tokens) + 40 input chars (~10 tokens) = ~70 tokens
        router.post(VLLM_URL).mock(
            return_value=httpx.Response(200, json=_ok_resp(total_tokens=None, content="y" * 240))
        )
        r1 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "x" * 40}]},
        )
        assert r1.status_code == 200

        # Second request needs ~15 tokens -> 70 + 15 > 80 -> 429
        r2 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "x" * 60}]},
        )

    assert r2.status_code == 429
    assert int(r2.headers["Retry-After"]) >= 1


async def test_gw04_tpm_reject_preserves_rpm_and_upstream_error_releases_tpm(
    rl_env: tuple[httpx.AsyncClient, _FakeClock],
) -> None:
    """GW-04: TPM rejection does not consume RPM; upstream 502 releases TPM reservation."""
    client, _ = rl_env
    headers = await _issue_key(client, rpm_limit=2, tpm_limit=50)

    with respx.mock as router:
        # 1) Huge prompt rejected by TPM -> does NOT consume RPM (remaining RPM still 2)
        r_tpm = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "x" * 240}],
            },
        )
        assert r_tpm.status_code == 429

        # 2) Small prompt (~30 tokens) fails with upstream 500 -> 502; consumes 1 RPM, releases TPM
        router.post(VLLM_URL).mock(return_value=httpx.Response(500, text="err"))
        r_502 = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "x" * 120}],
            },
        )
        assert r_502.status_code == 502

        # 3) Another ~30-token prompt succeeds because TPM was released & RPM still has 1 slot left
        router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=_ok_resp(total_tokens=30)))
        r_ok = await client.post(
            "/v1/chat/completions",
            headers=headers,
            json={
                "model": "qwen-14b-private",
                "messages": [{"role": "user", "content": "x" * 120}],
            },
        )
        assert r_ok.status_code == 200


async def test_gw04_rate_limit_isolated_across_virtual_keys(
    rl_env: tuple[httpx.AsyncClient, _FakeClock],
) -> None:
    """GW-04: Key A hitting 429 does not affect Key B's independent quota."""
    client, _ = rl_env
    headers_a = await _issue_key(client, tenant_name="ten-a", rpm_limit=1)
    headers_b = await _issue_key(client, tenant_name="ten-b", rpm_limit=5)

    with respx.mock as router:
        router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=_ok_resp()))
        assert (
            await client.post(
                "/v1/chat/completions",
                headers=headers_a,
                json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "a"}]},
            )
        ).status_code == 200
        assert (
            await client.post(
                "/v1/chat/completions",
                headers=headers_a,
                json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "a"}]},
            )
        ).status_code == 429

        resp_b = await client.post(
            "/v1/chat/completions",
            headers=headers_b,
            json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "b"}]},
        )
        assert resp_b.status_code == 200


async def test_gw04_unlimited_key_passes_without_429(
    rl_env: tuple[httpx.AsyncClient, _FakeClock],
) -> None:
    """GW-04: Key with rpm_limit=None and tpm_limit=None is never rate-limited."""
    client, _ = rl_env
    headers = await _issue_key(client, rpm_limit=None, tpm_limit=None)

    with respx.mock as router:
        router.post(VLLM_URL).mock(return_value=httpx.Response(200, json=_ok_resp()))
        for _ in range(5):
            r = await client.post(
                "/v1/chat/completions",
                headers=headers,
                json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "ok"}]},
            )
            assert r.status_code == 200


async def test_gw04_invalid_key_returns_401_before_rate_limit(
    rl_env: tuple[httpx.AsyncClient, _FakeClock],
) -> None:
    """GW-04: Invalid virtual key fails auth with 401 before touching rate limiter."""
    client, _ = rl_env
    resp = await client.post(
        "/v1/chat/completions",
        headers={"Authorization": "Bearer sk-maas-invalidkey0000000000000000000000"},
        json={"model": "qwen-14b-private", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_api_key"
