"""Control-plane billing summary, ledger, and export endpoints (/admin/v1/billing/*)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from maas_gateway.api.deps import get_billing_service
from maas_gateway.core.errors import InvalidRequestError
from maas_gateway.modules.billing import (
    BillingFilterQuery,
    BillingLedgerItemResponse,
    BillingLedgerListResponse,
    BillingLedgerQuery,
    BillingService,
    BillingSummaryQuery,
    BillingSummaryResponse,
)

router = APIRouter(prefix="/billing", tags=["admin-billing"])


@router.get("/summary", response_model=BillingSummaryResponse)
async def get_billing_summary(
    query: Annotated[BillingSummaryQuery, Query()],
    billing: Annotated[BillingService, Depends(get_billing_service)],
) -> BillingSummaryResponse:
    """Aggregate token usage and Decimal costs by tenant, cost_center, or model (BIL-04)."""
    return await billing.get_summary(query)


@router.get("/ledger", response_model=BillingLedgerListResponse)
async def list_billing_ledger(
    query: Annotated[BillingLedgerQuery, Query()],
    billing: Annotated[BillingService, Depends(get_billing_service)],
) -> BillingLedgerListResponse:
    """List usage_ledger records with filters and cursor pagination (BIL-04)."""
    return await billing.list_ledger(query)


@router.get("/export", response_model=None)
async def export_billing_ledger(
    query: Annotated[BillingFilterQuery, Query()],
    billing: Annotated[BillingService, Depends(get_billing_service)],
    export_format: Annotated[str, Query(alias="format")] = "csv",
) -> Response | list[BillingLedgerItemResponse]:
    """Export filtered usage_ledger records as CSV or JSON (BIL-04)."""
    fmt = export_format.strip().lower()
    if fmt == "csv":
        csv_body = await billing.export_csv(query)
        return Response(
            content=csv_body,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="maas-billing-export.csv"'},
        )
    if fmt == "json":
        return await billing.export_json(query)
    raise InvalidRequestError(
        f"Invalid export format '{export_format}'. Expected 'csv' or 'json'.",
        code="invalid_export_format",
        param="format",
    )
