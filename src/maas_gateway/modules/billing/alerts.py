"""Pluggable asynchronous webhook notifier for budget threshold alerts (BIL-03)."""

from typing import Protocol

import httpx
from pydantic import BaseModel, ConfigDict

from maas_gateway.core.logging import get_logger

_logger = get_logger("maas_gateway.billing.alerts")


class BudgetAlertPayload(BaseModel):
    """Sanitized webhook payload emitted when a cost center crosses a budget threshold."""

    model_config = ConfigDict(frozen=True)

    alert_id: str
    tenant_id: str
    cost_center_id: str
    billing_period: str
    threshold_pct: int
    monthly_budget: str
    spend_snapshot: str
    currency: str
    sent_at: str


class BudgetAlertNotifier(Protocol):
    """Pluggable protocol for delivering budget threshold alert notifications."""

    async def send(self, payload: BudgetAlertPayload) -> bool:
        """Deliver alert payload; return True on 2xx success, False otherwise (never raises)."""
        ...


class HttpWebhookNotifier:
    """Default async HTTP JSON webhook notifier reusing the shared httpx.AsyncClient."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        webhook_url: str,
        *,
        timeout_seconds: float = 5.0,
    ) -> None:
        self._http_client = http_client
        self._webhook_url = webhook_url
        self._timeout_seconds = timeout_seconds

    async def send(self, payload: BudgetAlertPayload) -> bool:
        """POST alert JSON to the configured webhook URL with explicit timeout."""
        if not self._webhook_url:
            return False
        try:
            resp = await self._http_client.post(
                self._webhook_url,
                json=payload.model_dump(),
                timeout=httpx.Timeout(self._timeout_seconds),
            )
        except httpx.HTTPError as exc:
            _logger.warning(
                "budget_alert_webhook_error",
                alert_id=payload.alert_id,
                cost_center_id=payload.cost_center_id,
                threshold_pct=payload.threshold_pct,
                exc_type=type(exc).__name__,
            )
            return False

        if 200 <= resp.status_code < 300:
            return True
        _logger.warning(
            "budget_alert_webhook_non_2xx",
            alert_id=payload.alert_id,
            cost_center_id=payload.cost_center_id,
            threshold_pct=payload.threshold_pct,
            status_code=resp.status_code,
        )
        return False
