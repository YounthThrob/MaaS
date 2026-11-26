"""Pydantic v2 DTOs, enums, and keyset pagination cursor codec for api-gateway (GW-01~03)."""

import base64
import binascii
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from maas_gateway.core.errors import InvalidRequestError

_MONEY_QUANT = Decimal("0.00000001")


class ComplianceLevel(str, Enum):
    """Data compliance classification."""

    L1_PUBLIC = "L1_PUBLIC"
    L2_INTERNAL = "L2_INTERNAL"
    L3_CONFIDENTIAL = "L3_CONFIDENTIAL"


class TenantStatus(str, Enum):
    """Tenant lifecycle status."""

    ACTIVE = "active"
    DISABLED = "disabled"


class LimitAction(str, Enum):
    """Cost center budget enforcement policy."""

    HARD_LIMIT = "hard_limit"
    ALERT_ONLY = "alert_only"


class KeyStatus(str, Enum):
    """Virtual API key lifecycle status."""

    ACTIVE = "active"
    REVOKED = "revoked"


def _format_money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return format(value.quantize(_MONEY_QUANT), "f")


def encode_created_id_cursor(created_at: datetime, record_id: str) -> str:
    """Encode (created_at, id) into a Base64URL cursor."""
    utc_dt = (
        created_at.replace(tzinfo=timezone.utc)
        if created_at.tzinfo is None
        else created_at.astimezone(timezone.utc)
    )
    raw = f"{utc_dt.isoformat()}|{record_id}".encode()
    return base64.urlsafe_b64encode(raw).decode("ascii")


def decode_created_id_cursor(cursor: str) -> tuple[datetime, str]:
    """Decode and validate a Base64URL (created_at|id) pagination cursor."""
    if not cursor or not cursor.strip():
        raise InvalidRequestError(
            "Invalid pagination cursor",
            code="invalid_cursor",
            param="cursor",
        )
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        ts_str, record_id = decoded.split("|", 1)
        parsed_dt = datetime.fromisoformat(ts_str)
    except (UnicodeEncodeError, UnicodeDecodeError, binascii.Error, ValueError) as exc:
        raise InvalidRequestError(
            "Invalid pagination cursor",
            code="invalid_cursor",
            param="cursor",
        ) from exc

    if not record_id:
        raise InvalidRequestError(
            "Invalid pagination cursor",
            code="invalid_cursor",
            param="cursor",
        )
    utc_dt = (
        parsed_dt.replace(tzinfo=timezone.utc)
        if parsed_dt.tzinfo is None
        else parsed_dt.astimezone(timezone.utc)
    )
    return utc_dt, record_id


class TenantCreateRequest(BaseModel):
    """Payload for POST /admin/v1/tenants."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    default_compliance_level: ComplianceLevel = ComplianceLevel.L1_PUBLIC
    safety_policy: dict[str, Any] = Field(default_factory=dict)  # Any: extensible JSON policy
    status: TenantStatus = TenantStatus.ACTIVE


class TenantResponse(BaseModel):
    """Serialized tenant record."""

    id: str
    name: str
    default_compliance_level: ComplianceLevel
    safety_policy: dict[str, Any]  # Any: extensible JSON policy
    status: TenantStatus
    created_at: datetime


class TenantListResponse(BaseModel):
    """Cursor-paginated list of tenants."""

    data: list[TenantResponse]
    next_cursor: str | None = None
    has_more: bool


class CostCenterCreateRequest(BaseModel):
    """Payload for POST /admin/v1/cost-centers."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    monthly_budget: Decimal | None = Field(default=None, ge=Decimal("0"))
    limit_action: LimitAction = LimitAction.HARD_LIMIT
    alert_thresholds: list[int] = Field(default_factory=lambda: [80, 95])


class CostCenterResponse(BaseModel):
    """Serialized cost center record."""

    id: str
    tenant_id: str
    name: str
    monthly_budget: Decimal | None
    current_spend: Decimal
    limit_action: LimitAction
    alert_thresholds: list[int]
    created_at: datetime

    @field_serializer("monthly_budget", "current_spend")
    def _serialize_money(self, value: Decimal | None) -> str | None:
        return _format_money(value)


class CostCenterListResponse(BaseModel):
    """Cursor-paginated list of cost centers."""

    data: list[CostCenterResponse]
    next_cursor: str | None = None
    has_more: bool


class VirtualKeyCreateRequest(BaseModel):
    """Payload for POST /admin/v1/keys."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: str = Field(min_length=1, max_length=64)
    cost_center_id: str = Field(min_length=1, max_length=64)
    name: str | None = Field(default=None, max_length=128)
    allowed_models: list[str] = Field(default_factory=lambda: ["*"])
    max_compliance_level: ComplianceLevel | None = None
    rpm_limit: int | None = None
    tpm_limit: int | None = None
    key_budget: Decimal | None = None
    budget_action: LimitAction = LimitAction.HARD_LIMIT
    expires_at: datetime | None = None


class VirtualKeyResponse(BaseModel):
    """Masked virtual key metadata (never contains plaintext api_key or key_hash)."""

    id: str
    tenant_id: str
    cost_center_id: str
    name: str | None
    key_prefix: str
    allowed_models: list[str]
    max_compliance_level: ComplianceLevel
    rpm_limit: int | None
    tpm_limit: int | None
    key_budget: Decimal | None
    budget_action: LimitAction = LimitAction.HARD_LIMIT
    status: KeyStatus
    expires_at: datetime | None
    created_at: datetime

    @field_serializer("key_budget")
    def _serialize_budget(self, value: Decimal | None) -> str | None:
        return _format_money(value)


class VirtualKeyIssuedResponse(VirtualKeyResponse):
    """One-time issuance response including plaintext api_key."""

    api_key: str


class VirtualKeyListResponse(BaseModel):
    """Cursor-paginated list of masked virtual keys."""

    data: list[VirtualKeyResponse]
    next_cursor: str | None = None
    has_more: bool


class VirtualKeyAuthRecord(BaseModel):
    """Immutable auth record returned by GatewayService.get_key_by_hash for data-plane auth."""

    model_config = ConfigDict(frozen=True)

    id: str
    tenant_id: str
    cost_center_id: str
    key_prefix: str
    allowed_models: tuple[str, ...]
    max_compliance_level: ComplianceLevel
    rpm_limit: int | None
    tpm_limit: int | None
    key_budget: Decimal | None
    key_budget_action: str = "hard_limit"
    cost_center_monthly_budget: Decimal | None = None
    cost_center_limit_action: str = "hard_limit"
    cost_center_alert_thresholds: tuple[int, ...] = (80, 95)
    safety_policy: dict[str, Any] = Field(default_factory=dict)  # Any: tenant JSON safety policy
    status: KeyStatus
    expires_at: datetime | None


class AuthContext(BaseModel):
    """Immutable authenticated caller context shared across data-plane endpoints."""

    model_config = ConfigDict(frozen=True)

    tenant_id: str
    cost_center_id: str
    key_id: str
    allowed_models: tuple[str, ...]
    max_compliance_level: ComplianceLevel
    rpm_limit: int | None = None
    tpm_limit: int | None = None
    key_budget: Decimal | None = None
    key_budget_action: str = "hard_limit"
    cost_center_monthly_budget: Decimal | None = None
    cost_center_limit_action: str = "hard_limit"
    cost_center_alert_thresholds: tuple[int, ...] = (80, 95)
    safety_policy: dict[str, Any] = Field(default_factory=dict)  # Any: tenant JSON safety policy
