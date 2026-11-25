"""End-to-end integration tests for /admin/v1/models CRUD API (REG-06, PRD §5.2)."""

import asyncio
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")
ADMIN_TOKEN = "test-admin-master-token"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


def _model_payload(model_id: str = "qwen-14b-private", **overrides: Any) -> dict[str, Any]:  # Any
    payload: dict[str, Any] = {
        "model_id": model_id,
        "provider": "vllm",
        "upstream_model": "Qwen2.5-14B-Instruct-AWQ",
        "api_base": "http://127.0.0.1:8000/v1",
        "api_key_ref": "VLLM_LOCAL_API_KEY",
        "context_window": 8192,
        "max_output_tokens": 4096,
        "capabilities": {
            "chat": True,
            "streaming": True,
            "tool_calling": True,
            "json_schema": True,
            "vision": False,
            "reasoning": False,
        },
        "quality_tier": 4,
        "baseline_ttft_ms": 350,
        "input_price_per_1m": "0.00000000",
        "output_price_per_1m": "0.00000000",
        "deployment_region": "cn-xinjiang-private",
        "deployment_type": "private_gpu",
        "compliance_level": "L3_CONFIDENTIAL",
    }
    payload.update(overrides)
    return payload


@pytest.fixture
async def client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[httpx.AsyncClient]:
    """Provide an AsyncClient wired to a migrated temp SQLite gateway with admin token."""
    monkeypatch.setenv("VLLM_LOCAL_API_KEY", "sk-real-upstream-secret-never-expose")
    db_url = f"sqlite+aiosqlite:///{(tmp_path / 'admin_models.db').as_posix()}"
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
    )
    app = create_app(settings=settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as ac:
            yield ac


async def test_reg06_create_private_4090_model_returns_201(client: httpx.AsyncClient) -> None:
    """REG-06: POST /admin/v1/models creates a private 4090 model without leaking secrets."""
    resp = await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=_model_payload())
    assert resp.status_code == 201
    assert HEX32_PATTERN.match(resp.headers["X-Maas-Trace-Id"])
    body = resp.json()
    assert body["model_id"] == "qwen-14b-private"
    assert body["health_status"] == "active"
    assert body["currency"] == "CNY"
    assert body["api_key_ref"] == "VLLM_LOCAL_API_KEY"
    assert "sk-real-upstream-secret-never-expose" not in resp.text


async def test_reg06_create_duplicate_model_returns_409(client: httpx.AsyncClient) -> None:
    """REG-06: Duplicate model_id returns 409 model_already_exists."""
    r1 = await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=_model_payload())
    assert r1.status_code == 201

    r2 = await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=_model_payload())
    assert r2.status_code == 409
    assert r2.json()["error"]["type"] == "invalid_request_error"
    assert r2.json()["error"]["code"] == "model_already_exists"
    assert HEX32_PATTERN.match(r2.headers["X-Maas-Trace-Id"])


@pytest.mark.parametrize(
    "bad_overrides",
    [
        {"input_price_per_1m": "-1"},
        {"quality_tier": 9},
        {"compliance_level": "L99_INVALID"},
    ],
)
async def test_reg06_create_invalid_model_payload_returns_400(
    client: httpx.AsyncClient,
    bad_overrides: dict[str, Any],  # Any: invalid field overrides
) -> None:
    """REG-06: Invalid model creation fields return 400 invalid_request."""
    resp = await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json=_model_payload(**bad_overrides),
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["type"] == "invalid_request_error"
    assert resp.json()["error"]["code"] == "invalid_request"


async def test_reg06_list_models_cursor_pagination(client: httpx.AsyncClient) -> None:
    """REG-06: GET /admin/v1/models paginates deterministically with limit + cursor."""
    for mid in ("model-c", "model-a", "model-b"):
        r = await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=_model_payload(mid))
        assert r.status_code == 201

    page1 = await client.get("/admin/v1/models?limit=2", headers=ADMIN_HEADERS)
    assert page1.status_code == 200
    body1 = page1.json()
    assert [m["model_id"] for m in body1["data"]] == ["model-a", "model-b"]
    assert body1["has_more"] is True
    assert body1["next_cursor"]

    page2 = await client.get(
        f"/admin/v1/models?limit=2&cursor={body1['next_cursor']}",
        headers=ADMIN_HEADERS,
    )
    assert page2.status_code == 200
    body2 = page2.json()
    assert [m["model_id"] for m in body2["data"]] == ["model-c"]
    assert body2["has_more"] is False
    assert body2["next_cursor"] is None


async def test_reg06_list_models_filter_status_and_compliance(client: httpx.AsyncClient) -> None:
    """REG-06: GET /admin/v1/models filters by status and compliance_level."""
    await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json=_model_payload("priv-active"),
    )
    await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json=_model_payload(
            "cloud-disabled",
            provider="deepseek",
            deployment_type="public_api",
            compliance_level="L1_PUBLIC",
            health_status="disabled",
        ),
    )

    resp = await client.get(
        "/admin/v1/models?status=active&compliance_level=L3_CONFIDENTIAL",
        headers=ADMIN_HEADERS,
    )
    assert resp.status_code == 200
    ids = [m["model_id"] for m in resp.json()["data"]]
    assert ids == ["priv-active"]
    assert "sk-real-upstream-secret-never-expose" not in resp.text


@pytest.mark.parametrize(
    "query_string",
    ["limit=0", "limit=101", "cursor=corrupted!!!"],
)
async def test_reg06_list_models_invalid_pagination_returns_400(
    client: httpx.AsyncClient,
    query_string: str,
) -> None:
    """REG-06: Invalid limit or corrupted cursor returns 400 invalid_request."""
    resp = await client.get(f"/admin/v1/models?{query_string}", headers=ADMIN_HEADERS)
    assert resp.status_code == 400
    assert resp.json()["error"]["type"] == "invalid_request_error"
    assert resp.json()["error"]["code"] == "invalid_request"


async def test_reg06_get_model_detail_returns_200(client: httpx.AsyncClient) -> None:
    """REG-06: GET /admin/v1/models/{model_id} returns 200 with exact Decimal strings."""
    await client.post(
        "/admin/v1/models",
        headers=ADMIN_HEADERS,
        json=_model_payload(input_price_per_1m="0.12345678"),
    )
    resp = await client.get("/admin/v1/models/qwen-14b-private", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert body["model_id"] == "qwen-14b-private"
    assert body["input_price_per_1m"] == "0.12345678"
    assert "sk-real-upstream-secret-never-expose" not in resp.text


async def test_reg06_get_missing_model_returns_404(client: httpx.AsyncClient) -> None:
    """REG-06: GET missing model returns 404 model_not_found."""
    resp = await client.get("/admin/v1/models/non-existent-model", headers=ADMIN_HEADERS)
    assert resp.status_code == 404
    assert resp.json()["error"]["type"] == "invalid_request_error"
    assert resp.json()["error"]["code"] == "model_not_found"


async def test_reg06_patch_model_partial_update_returns_200(client: httpx.AsyncClient) -> None:
    """REG-06: PATCH updates submitted fields only and preserves unspecified fields."""
    await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=_model_payload())
    resp = await client.patch(
        "/admin/v1/models/qwen-14b-private",
        headers=ADMIN_HEADERS,
        json={"input_price_per_1m": "1.50000000", "health_status": "disabled"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["input_price_per_1m"] == "1.50000000"
    assert body["health_status"] == "disabled"
    assert body["context_window"] == 8192


async def test_reg06_patch_missing_model_returns_404(client: httpx.AsyncClient) -> None:
    """REG-06: PATCH on missing model returns 404 model_not_found."""
    resp = await client.patch(
        "/admin/v1/models/missing-model",
        headers=ADMIN_HEADERS,
        json={"health_status": "disabled"},
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "model_not_found"


@pytest.mark.parametrize(
    "bad_patch",
    [
        {"model_id": "renamed-id"},
        {"health_status": "unknown"},
        {"context_window": None},
    ],
)
async def test_reg06_patch_invalid_or_forbidden_fields_returns_400(
    client: httpx.AsyncClient,
    bad_patch: dict[str, Any],  # Any: invalid PATCH payloads
) -> None:
    """REG-06: PATCH with forbidden model_id, invalid enum, or null returns 400."""
    await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=_model_payload())
    resp = await client.patch(
        "/admin/v1/models/qwen-14b-private",
        headers=ADMIN_HEADERS,
        json=bad_patch,
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["type"] == "invalid_request_error"
    assert resp.json()["error"]["code"] == "invalid_request"


async def test_reg06_delete_model_returns_204(client: httpx.AsyncClient) -> None:
    """REG-06: DELETE removes model, returns 204 with trace header, and subsequent GET is 404."""
    await client.post("/admin/v1/models", headers=ADMIN_HEADERS, json=_model_payload())
    del_resp = await client.delete("/admin/v1/models/qwen-14b-private", headers=ADMIN_HEADERS)
    assert del_resp.status_code == 204
    assert del_resp.content == b""
    assert HEX32_PATTERN.match(del_resp.headers["X-Maas-Trace-Id"])

    get_resp = await client.get("/admin/v1/models/qwen-14b-private", headers=ADMIN_HEADERS)
    assert get_resp.status_code == 404


async def test_reg06_delete_missing_model_returns_404(client: httpx.AsyncClient) -> None:
    """REG-06: DELETE on missing model returns 404 model_not_found."""
    resp = await client.delete("/admin/v1/models/missing-model", headers=ADMIN_HEADERS)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "model_not_found"
