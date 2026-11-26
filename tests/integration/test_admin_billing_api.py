"""Integration tests for /admin/v1/billing/{summary,ledger,export} endpoints (BIL-04)."""

import asyncio
import csv
import io
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import cast

import httpx
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr

from maas_gateway.core.config import Settings
from maas_gateway.main import create_app
from maas_gateway.modules.billing import BillingService, UsageRecordInput

REPO_ROOT = Path(__file__).resolve().parents[2]
ADMIN_TOKEN = "test-admin-token-billing-query"
ADMIN_HEADERS = {"Authorization": f"Bearer {ADMIN_TOKEN}"}


class _MutableClock:
    def __init__(self, current: datetime) -> None:
        self._current = current

    def now(self) -> datetime:
        return self._current

    def advance(self, delta: timedelta) -> None:
        self._current += delta


async def _make_app_client(
    tmp_path: Path,
    *,
    name: str = "billing_query.db",
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, _MutableClock]]:
    db_url = f"sqlite+aiosqlite:///{(tmp_path / name).as_posix()}"
    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    clock = _MutableClock(datetime(2026, 11, 26, 10, 0, 0, tzinfo=timezone.utc))
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        env="test",
        database_url=db_url,
        models_config="",
        admin_master_token=SecretStr(ADMIN_TOKEN),
        key_hash_salt=SecretStr("billing-query-salt"),
        healthcheck_enabled=False,
    )
    app = create_app(settings=settings, clock=clock)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield app, client, clock


async def _seed_ledger_entries(billing: BillingService, clock: _MutableClock) -> None:
    rows = [
        ("ten_a", "cc_a1", "key_a1", "model-1", 1000, 500, "10.00", "20.00"),  # 0.02
        ("ten_a", "cc_a1", "key_a1", "model-1", 2000, 1000, "10.00", "20.00"),  # 0.04
        ("ten_a", "cc_a2", "key_a2", "model-2", 1000, 1000, "5.00", "5.00"),  # 0.01
        ("ten_b", "cc_b1", "key_b1", "model-1", 3000, 0, "10.00", "20.00"),  # 0.03
        ("ten_a", "cc_a1", "key_a1", "model-2", 1000, 1000, "5.00", "5.00"),  # 0.01
    ]
    for idx, (ten, cc, key, model, p_tok, c_tok, in_p, out_p) in enumerate(rows):
        clock.advance(timedelta(seconds=idx + 1))
        billing.enqueue_usage(
            UsageRecordInput(
                trace_id=f"{idx + 1:032x}",
                tenant_id=ten,
                cost_center_id=cc,
                key_id=key,
                model_id=model,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                input_price_per_1m=Decimal(in_p),
                output_price_per_1m=Decimal(out_p),
                currency="CNY",
            )
        )
    await billing.flush()


async def test_bil04_summary_aggregation_by_dimension_200(tmp_path: Path) -> None:
    """BIL-04: GET /admin/v1/billing/summary aggregates exact Decimal costs by dimension."""
    async for app, client, clock in _make_app_client(tmp_path, name="summary.db"):
        billing = cast(BillingService, app.state.billing_service)
        await _seed_ledger_entries(billing, clock)

        resp = await client.get(
            "/admin/v1/billing/summary",
            headers=ADMIN_HEADERS,
            params={"tenant_id": "ten_a", "group_by": "model"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["group_by"] == "model"
        by_model = {item["group_key"]: item for item in body["data"]}
        assert by_model["model-1"]["request_count"] == 2
        assert by_model["model-1"]["total_tokens"] == 4500
        assert by_model["model-1"]["total_cost"] == "0.06000000"
        assert by_model["model-2"]["request_count"] == 2
        assert by_model["model-2"]["total_cost"] == "0.02000000"


async def test_bil04_ledger_cursor_pagination_200(tmp_path: Path) -> None:
    """BIL-04: GET /admin/v1/billing/ledger paginates all matching rows without duplicates."""
    async for app, client, clock in _make_app_client(tmp_path, name="ledger_page.db"):
        billing = cast(BillingService, app.state.billing_service)
        await _seed_ledger_entries(billing, clock)

        seen_ids: list[str] = []
        cursor: str | None = None
        while True:
            params: dict[str, str | int] = {"limit": 2}
            if cursor is not None:
                params["cursor"] = cursor
            resp = await client.get(
                "/admin/v1/billing/ledger",
                headers=ADMIN_HEADERS,
                params=params,
            )
            assert resp.status_code == 200
            page = resp.json()
            seen_ids.extend(item["id"] for item in page["data"])
            if not page["has_more"]:
                assert page["next_cursor"] is None
                break
            cursor = page["next_cursor"]

        assert len(seen_ids) == 5
        assert len(set(seen_ids)) == 5


async def test_bil04_export_csv_and_json_200(tmp_path: Path) -> None:
    """BIL-04: GET /admin/v1/billing/export supports CSV with header, JSON, and 400 invalid fmt."""
    async for app, client, clock in _make_app_client(tmp_path, name="export.db"):
        billing = cast(BillingService, app.state.billing_service)
        await _seed_ledger_entries(billing, clock)

        r_csv = await client.get(
            "/admin/v1/billing/export",
            headers=ADMIN_HEADERS,
            params={"format": "csv", "tenant_id": "ten_a"},
        )
        assert r_csv.status_code == 200
        assert r_csv.headers["content-type"].startswith("text/csv")
        assert "attachment" in r_csv.headers["content-disposition"]
        csv_rows = list(csv.DictReader(io.StringIO(r_csv.text)))
        assert len(csv_rows) == 4
        assert all(row["tenant_id"] == "ten_a" for row in csv_rows)

        r_json = await client.get(
            "/admin/v1/billing/export",
            headers=ADMIN_HEADERS,
            params={"format": "json", "tenant_id": "ten_b"},
        )
        assert r_json.status_code == 200
        assert len(r_json.json()) == 1
        assert r_json.json()[0]["total_cost"] == "0.03000000"

        r_bad = await client.get(
            "/admin/v1/billing/export",
            headers=ADMIN_HEADERS,
            params={"format": "xlsx"},
        )
        assert r_bad.status_code == 400
        assert r_bad.json()["error"]["code"] == "invalid_export_format"


async def test_bil04_unauthorized_returns_401(tmp_path: Path) -> None:
    """BIL-04: /admin/v1/billing/* requires valid Admin Master Token."""
    async for _app, client, _clock in _make_app_client(tmp_path, name="unauth.db"):
        for path in (
            "/admin/v1/billing/summary",
            "/admin/v1/billing/ledger",
            "/admin/v1/billing/export",
        ):
            resp = await client.get(path)
            assert resp.status_code == 401
            assert resp.json()["error"]["code"] == "invalid_admin_token"
