"""Unit tests for control-plane registry DTOs and cursor pagination codec (REG-06)."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from maas_gateway.core.errors import InvalidRequestError
from maas_gateway.modules.registry.schemas import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCreateRequest,
    ModelListQuery,
    ModelResponse,
    ModelUpdateRequest,
    ProviderType,
    decode_model_cursor,
    encode_model_cursor,
)


def test_reg06_cursor_encode_decode_roundtrip() -> None:
    """REG-06: Cursor codec round-trips model_id cleanly."""
    cursor = encode_model_cursor("qwen-14b-private")
    assert decode_model_cursor(cursor) == "qwen-14b-private"


@pytest.mark.parametrize(
    "bad_cursor",
    ["", "   ", "not-valid-base64!!!", "e30=", "Im5vdC1hLWRpY3Qi", "eyJ3cm9uZyI6MX0="],
)
def test_reg06_cursor_decode_rejects_corrupted_values(bad_cursor: str) -> None:
    """REG-06: Corrupted pagination cursor raises InvalidRequestError(400)."""
    with pytest.raises(InvalidRequestError) as exc_info:
        decode_model_cursor(bad_cursor)
    assert exc_info.value.http_status == 400
    assert exc_info.value.code == "invalid_request"
    assert exc_info.value.param == "cursor"


def test_reg06_model_create_and_response_serialization() -> None:
    """REG-06: ModelCreateRequest validates defaults and ModelResponse formats Decimal prices."""
    req = ModelCreateRequest(
        model_id="qwen-14b-private",
        provider=ProviderType.VLLM,
        upstream_model="Qwen2.5-14B-Instruct-AWQ",
        api_base="http://127.0.0.1:8000/v1",
        api_key_ref="VLLM_LOCAL_API_KEY",
        context_window=8192,
        max_output_tokens=4096,
        quality_tier=4,
        baseline_ttft_ms=350,
        input_price_per_1m=Decimal("1.5"),
        output_price_per_1m=Decimal("0.12345678"),
        deployment_region="cn-xinjiang-private",
        deployment_type=DeploymentType.PRIVATE_GPU,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
    )
    resp = ModelResponse.from_record(req.to_record())
    dumped = resp.model_dump(mode="json")
    assert dumped["input_price_per_1m"] == "1.50000000"
    assert dumped["output_price_per_1m"] == "0.12345678"
    assert dumped["currency"] == "CNY"
    assert dumped["health_status"] == "active"
    assert dumped["api_key_ref"] == "VLLM_LOCAL_API_KEY"


def test_reg06_model_update_forbids_model_id_unknown_and_null_non_nullable() -> None:
    """REG-06: ModelUpdateRequest forbids model_id, unknown fields, and null non-nullable fields."""
    with pytest.raises(ValidationError):
        ModelUpdateRequest.model_validate({"model_id": "renamed"})

    with pytest.raises(ValidationError):
        ModelUpdateRequest.model_validate({"unknown_field": 123})

    with pytest.raises(ValidationError):
        ModelUpdateRequest.model_validate({"context_window": None})

    with pytest.raises(ValidationError):
        ModelUpdateRequest.model_validate({"health_status": "unknown"})

    # Clearing nullable api_key_ref is allowed
    valid_clear = ModelUpdateRequest.model_validate({"api_key_ref": None})
    assert "api_key_ref" in valid_clear.model_fields_set
    assert valid_clear.api_key_ref is None


def test_reg06_model_list_query_bounds() -> None:
    """REG-06: ModelListQuery enforces limit 1..100 and valid enum filters."""
    default_q = ModelListQuery()
    assert default_q.limit == 20
    assert default_q.status is None

    filtered = ModelListQuery(
        limit=10,
        status=HealthStatus.ACTIVE,
        compliance_level=ComplianceLevel.L3_CONFIDENTIAL,
    )
    assert filtered.limit == 10

    with pytest.raises(ValidationError):
        ModelListQuery(limit=0)
    with pytest.raises(ValidationError):
        ModelListQuery(limit=101)
