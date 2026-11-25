"""Pydantic v2 immutable DTOs and validation contracts for Model Registry (REG-01~04)."""

import base64
import binascii
import json
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import Enum
from typing import Literal
from urllib.parse import urlparse

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from maas_gateway.core.errors import InvalidRequestError
from maas_gateway.core.security import validate_secret_ref_name

_MAX_PRICE_DECIMAL_PLACES = 8
_PRICE_QUANT = Decimal("0.00000001")


class ProviderType(str, Enum):
    """Supported upstream inference providers."""

    VLLM = "vllm"
    SGLANG = "sglang"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    DEEPSEEK = "deepseek"
    QWEN = "qwen"
    OPENAI_COMPATIBLE = "openai_compatible"


class DeploymentType(str, Enum):
    """Model deployment topology."""

    PRIVATE_GPU = "private_gpu"
    PUBLIC_API = "public_api"


class ComplianceLevel(str, Enum):
    """Data compliance classification."""

    L1_PUBLIC = "L1_PUBLIC"
    L2_INTERNAL = "L2_INTERNAL"
    L3_CONFIDENTIAL = "L3_CONFIDENTIAL"


class HealthStatus(str, Enum):
    """Model availability status."""

    ACTIVE = "active"
    DEGRADED = "degraded"
    DISABLED = "disabled"


class ModelCapabilities(BaseModel):
    """Six-dimension boolean capability matrix for a registered model (REG-02)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    chat: bool = True
    streaming: bool = True
    tool_calling: bool = False
    json_schema: bool = False
    vision: bool = False
    reasoning: bool = False


def _coerce_price_decimal(value: object) -> Decimal:
    """Convert raw numeric/string input into a finite non-negative Decimal (<= 8 dp)."""
    if isinstance(value, bool):
        raise ValueError("Price must be a non-negative decimal number, not boolean")
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Price must be a valid decimal number") from exc

    if not dec.is_finite():
        raise ValueError("Price must be a finite decimal number")
    if dec < Decimal("0"):
        raise ValueError("Price must be greater than or equal to 0")

    exponent = dec.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -_MAX_PRICE_DECIMAL_PLACES:
        raise ValueError(f"Price supports at most {_MAX_PRICE_DECIMAL_PLACES} decimal places")
    return dec


class ModelRecord(BaseModel):
    """Immutable registered model metadata contract (REG-01~04)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    model_id: str = Field(min_length=1, max_length=128)
    provider: ProviderType
    upstream_model: str = Field(min_length=1, max_length=256)
    api_base: str = Field(min_length=1, max_length=512)
    api_key_ref: str | None = Field(default=None, max_length=128)
    context_window: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)

    capabilities: ModelCapabilities = Field(default_factory=ModelCapabilities)
    quality_tier: int = Field(ge=1, le=5)
    baseline_ttft_ms: int = Field(gt=0)

    input_price_per_1m: Decimal = Field(default=Decimal("0"))
    output_price_per_1m: Decimal = Field(default=Decimal("0"))
    currency: str = Field(default="CNY", min_length=1, max_length=8)

    deployment_region: str = Field(min_length=1, max_length=64)
    deployment_type: DeploymentType
    compliance_level: ComplianceLevel
    health_status: HealthStatus = Field(default=HealthStatus.ACTIVE)

    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("api_base must be a valid HTTP or HTTPS URL")
        return value.strip()

    @field_validator("api_key_ref", mode="before")
    @classmethod
    def _validate_api_key_ref(cls, value: object) -> str | None:
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ValueError("api_key_ref must be an environment variable name string")
        return validate_secret_ref_name(value)

    @field_validator("input_price_per_1m", "output_price_per_1m", mode="before")
    @classmethod
    def _validate_price(cls, value: object) -> Decimal:
        return _coerce_price_decimal(value)

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> "ModelRecord":
        if self.max_output_tokens > self.context_window:
            raise ValueError("max_output_tokens must not exceed context_window")
        if (
            self.compliance_level is ComplianceLevel.L3_CONFIDENTIAL
            and self.deployment_type is not DeploymentType.PRIVATE_GPU
        ):
            raise ValueError(
                "compliance_level L3_CONFIDENTIAL requires deployment_type private_gpu"
            )
        return self


class ModelsConfigFile(BaseModel):
    """Root structure of config/models.yaml."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    models: list[ModelRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_unique_model_ids(self) -> "ModelsConfigFile":
        seen: set[str] = set()
        duplicates: list[str] = []
        for model in self.models:
            if model.model_id in seen:
                duplicates.append(model.model_id)
            seen.add(model.model_id)
        if duplicates:
            dup_str = ", ".join(sorted(set(duplicates)))
            raise ValueError(f"Duplicate model_id entries in models config: {dup_str}")
        return self


def encode_model_cursor(last_model_id: str) -> str:
    """Encode a keyset pagination cursor for model_id ordering."""
    payload = json.dumps({"last_model_id": last_model_id}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def decode_model_cursor(cursor: str) -> str:
    """Decode and validate an opaque keyset pagination cursor."""
    if not cursor or not cursor.strip():
        raise InvalidRequestError("Invalid pagination cursor", param="cursor")
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeEncodeError, UnicodeDecodeError, binascii.Error, json.JSONDecodeError) as exc:
        raise InvalidRequestError("Invalid pagination cursor", param="cursor") from exc

    if not isinstance(parsed, dict) or set(parsed.keys()) != {"last_model_id"}:
        raise InvalidRequestError("Invalid pagination cursor", param="cursor")
    last_id = parsed.get("last_model_id")
    if not isinstance(last_id, str) or not last_id:
        raise InvalidRequestError("Invalid pagination cursor", param="cursor")
    return last_id


class ModelCreateRequest(BaseModel):
    """Control-plane payload for POST /admin/v1/models."""

    model_config = ConfigDict(extra="forbid")

    model_id: str = Field(min_length=1, max_length=128)
    provider: ProviderType
    upstream_model: str = Field(min_length=1, max_length=256)
    api_base: str = Field(min_length=1, max_length=512)
    api_key_ref: str | None = Field(default=None, max_length=128)
    context_window: int = Field(gt=0)
    max_output_tokens: int = Field(gt=0)

    capabilities: ModelCapabilities = Field(default_factory=ModelCapabilities)
    quality_tier: int = Field(ge=1, le=5)
    baseline_ttft_ms: int = Field(gt=0)

    input_price_per_1m: Decimal = Field(default=Decimal("0"))
    output_price_per_1m: Decimal = Field(default=Decimal("0"))
    currency: str = Field(default="CNY", min_length=1, max_length=8)

    deployment_region: str = Field(min_length=1, max_length=64)
    deployment_type: DeploymentType
    compliance_level: ComplianceLevel
    health_status: HealthStatus = Field(default=HealthStatus.ACTIVE)

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, value: str) -> str:
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("api_base must be a valid HTTP or HTTPS URL")
        return value.strip()

    @field_validator("api_key_ref", mode="before")
    @classmethod
    def _validate_api_key_ref(cls, value: object) -> str | None:
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ValueError("api_key_ref must be an environment variable name string")
        return validate_secret_ref_name(value)

    @field_validator("input_price_per_1m", "output_price_per_1m", mode="before")
    @classmethod
    def _validate_price(cls, value: object) -> Decimal:
        return _coerce_price_decimal(value)

    @model_validator(mode="after")
    def _validate_cross_fields(self) -> "ModelCreateRequest":
        if self.max_output_tokens > self.context_window:
            raise ValueError("max_output_tokens must not exceed context_window")
        if (
            self.compliance_level is ComplianceLevel.L3_CONFIDENTIAL
            and self.deployment_type is not DeploymentType.PRIVATE_GPU
        ):
            raise ValueError(
                "compliance_level L3_CONFIDENTIAL requires deployment_type private_gpu"
            )
        return self

    def to_record(self) -> ModelRecord:
        """Convert validated create payload to an immutable ModelRecord."""
        return ModelRecord(**self.model_dump())


class ModelUpdateRequest(BaseModel):
    """Control-plane partial update payload for PATCH /admin/v1/models/{model_id}."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderType | None = None
    upstream_model: str | None = Field(default=None, min_length=1, max_length=256)
    api_base: str | None = Field(default=None, min_length=1, max_length=512)
    api_key_ref: str | None = Field(default=None, max_length=128)
    context_window: int | None = Field(default=None, gt=0)
    max_output_tokens: int | None = Field(default=None, gt=0)

    capabilities: ModelCapabilities | None = None
    quality_tier: int | None = Field(default=None, ge=1, le=5)
    baseline_ttft_ms: int | None = Field(default=None, gt=0)

    input_price_per_1m: Decimal | None = None
    output_price_per_1m: Decimal | None = None
    currency: str | None = Field(default=None, min_length=1, max_length=8)

    deployment_region: str | None = Field(default=None, min_length=1, max_length=64)
    deployment_type: DeploymentType | None = None
    compliance_level: ComplianceLevel | None = None
    health_status: HealthStatus | None = None

    @field_validator("api_base")
    @classmethod
    def _validate_api_base(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("api_base must be a valid HTTP or HTTPS URL")
        return value.strip()

    @field_validator("api_key_ref", mode="before")
    @classmethod
    def _validate_api_key_ref(cls, value: object) -> str | None:
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ValueError("api_key_ref must be an environment variable name string")
        return validate_secret_ref_name(value)

    @field_validator("input_price_per_1m", "output_price_per_1m", mode="before")
    @classmethod
    def _validate_price(cls, value: object) -> Decimal | None:
        if value is None:
            return None
        return _coerce_price_decimal(value)

    @model_validator(mode="after")
    def _reject_null_on_non_nullable_fields(self) -> "ModelUpdateRequest":
        for field_name in self.model_fields_set:
            if field_name != "api_key_ref" and getattr(self, field_name) is None:
                raise ValueError(f"Field '{field_name}' cannot be null")
        return self


class ModelResponse(BaseModel):
    """Control-plane serialized model metadata response (never contains resolved secrets)."""

    model_id: str
    provider: ProviderType
    upstream_model: str
    api_base: str
    api_key_ref: str | None
    context_window: int
    max_output_tokens: int
    capabilities: ModelCapabilities
    quality_tier: int
    baseline_ttft_ms: int
    input_price_per_1m: Decimal
    output_price_per_1m: Decimal
    currency: str
    deployment_region: str
    deployment_type: DeploymentType
    compliance_level: ComplianceLevel
    health_status: HealthStatus
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @field_serializer("input_price_per_1m", "output_price_per_1m")
    def _serialize_decimal(self, value: Decimal) -> str:
        return format(value.quantize(_PRICE_QUANT), "f")

    @classmethod
    def from_record(cls, record: ModelRecord) -> "ModelResponse":
        """Build a response DTO from an immutable ModelRecord."""
        return cls(**record.model_dump())


class ModelListQuery(BaseModel):
    """Query parameters for GET /admin/v1/models."""

    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = None
    status: HealthStatus | None = None
    provider: ProviderType | None = None
    deployment_type: DeploymentType | None = None
    compliance_level: ComplianceLevel | None = None


class ModelListResponse(BaseModel):
    """Cursor-paginated response for GET /admin/v1/models."""

    data: list[ModelResponse]
    has_more: bool
    next_cursor: str | None = None


class OpenAIModelObject(BaseModel):
    """OpenAI-compatible model object for GET /v1/models (excludes internal config)."""

    id: str
    object: Literal["model"] = "model"
    created: int
    owned_by: str


class OpenAIModelListResponse(BaseModel):
    """OpenAI-compatible model list envelope for GET /v1/models."""

    object: Literal["list"] = "list"
    data: list[OpenAIModelObject]


class ModelHealthCheckResult(BaseModel):
    """Immutable result payload for a single-model health probe (REG-05, PRD §5.2)."""

    model_config = ConfigDict(frozen=True)

    model_id: str
    healthy: bool
    health_status: HealthStatus
    previous_status: HealthStatus
    latency_ms: int = Field(ge=0)
    checked_at: datetime
    error: str | None = None
