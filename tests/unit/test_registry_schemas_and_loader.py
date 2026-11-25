"""Unit tests for REG-01~04 registry schemas and YAML configuration loader."""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from maas_gateway.modules.registry.loader import RegistryConfigError, load_models_config
from maas_gateway.modules.registry.schemas import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelRecord,
    ProviderType,
)


def _base_model_dict(**overrides: Any) -> dict[str, Any]:  # Any: test fixture builder kwargs
    data: dict[str, Any] = {
        "model_id": "qwen-14b-private",
        "provider": "vllm",
        "upstream_model": "Qwen2.5-14B-Instruct-AWQ",
        "api_base": "http://127.0.0.1:8000/v1",
        "api_key_ref": None,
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
    data.update(overrides)
    return data


def test_reg01_valid_private_and_cloud_model_metadata() -> None:
    """REG-01: Private vLLM and cloud DeepSeek metadata validate with default active status."""
    private_model = ModelRecord.model_validate(_base_model_dict())
    cloud_model = ModelRecord.model_validate(
        _base_model_dict(
            model_id="deepseek-chat",
            provider="deepseek",
            upstream_model="deepseek-chat",
            api_base="https://api.deepseek.com/v1",
            api_key_ref="DEEPSEEK_API_KEY",
            deployment_region="global-cloud",
            deployment_type="public_api",
            compliance_level="L1_PUBLIC",
        )
    )

    assert private_model.provider is ProviderType.VLLM
    assert private_model.health_status is HealthStatus.ACTIVE
    assert private_model.api_key_ref is None
    assert cloud_model.provider is ProviderType.DEEPSEEK
    assert cloud_model.api_key_ref == "DEEPSEEK_API_KEY"
    assert cloud_model.health_status is HealthStatus.ACTIVE


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_output_tokens": 9000, "context_window": 8192},
        {"api_base": "ftp://invalid-scheme/v1"},
        {"api_base": "not-a-url"},
        {"context_window": 0},
        {"context_window": -100},
        {"api_key_ref": "sk-plaintext-key"},
    ],
)
def test_reg01_rejects_invalid_base_metadata(overrides: dict[str, Any]) -> None:  # Any: test cases
    """REG-01: Reject invalid max_output_tokens, api_base, context_window, or plaintext key ref."""
    with pytest.raises(ValidationError):
        ModelRecord.model_validate(_base_model_dict(**overrides))


def test_reg02_capabilities_and_performance_baseline() -> None:
    """REG-02: Preserve all 6 boolean capabilities, quality_tier, and baseline_ttft_ms."""
    record = ModelRecord.model_validate(_base_model_dict())
    assert record.capabilities.chat is True
    assert record.capabilities.streaming is True
    assert record.capabilities.tool_calling is True
    assert record.capabilities.json_schema is True
    assert record.capabilities.vision is False
    assert record.capabilities.reasoning is False
    assert record.quality_tier == 4
    assert record.baseline_ttft_ms == 350


@pytest.mark.parametrize(
    "overrides",
    [
        {"quality_tier": 0},
        {"quality_tier": 6},
        {"baseline_ttft_ms": 0},
        {"baseline_ttft_ms": -10},
    ],
)
def test_reg02_rejects_out_of_range_quality_or_ttft(
    overrides: dict[str, Any],  # Any: parametrized invalid field overrides
) -> None:
    """REG-02: Reject quality_tier outside 1-5 or non-positive baseline_ttft_ms."""
    with pytest.raises(ValidationError):
        ModelRecord.model_validate(_base_model_dict(**overrides))


def test_reg03_decimal_pricing_precision_and_default_currency() -> None:
    """REG-03: Preserve exact 8-decimal Decimal prices and default currency CNY."""
    record = ModelRecord.model_validate(
        _base_model_dict(input_price_per_1m="0.12345678", output_price_per_1m=2.50)
    )
    assert record.input_price_per_1m == Decimal("0.12345678")
    assert record.output_price_per_1m == Decimal("2.5")
    assert record.currency == "CNY"


@pytest.mark.parametrize(
    "overrides",
    [
        {"input_price_per_1m": "-0.01"},
        {"output_price_per_1m": -1},
        {"input_price_per_1m": "NaN"},
        {"input_price_per_1m": "0.123456789"},
    ],
)
def test_reg03_rejects_negative_pricing(
    overrides: dict[str, Any],  # Any: parametrized invalid pricing overrides
) -> None:
    """REG-03: Reject negative, non-finite, or >8 decimal pricing values."""
    with pytest.raises(ValidationError):
        ModelRecord.model_validate(_base_model_dict(**overrides))


def test_reg04_deployment_and_compliance_levels() -> None:
    """REG-04: Validate private GPU L3_CONFIDENTIAL and public API L1_PUBLIC models."""
    private = ModelRecord.model_validate(_base_model_dict())
    public = ModelRecord.model_validate(
        _base_model_dict(
            model_id="cloud-fast",
            deployment_region="global-cloud",
            deployment_type="public_api",
            compliance_level="L1_PUBLIC",
        )
    )
    assert private.deployment_type is DeploymentType.PRIVATE_GPU
    assert private.compliance_level is ComplianceLevel.L3_CONFIDENTIAL
    assert public.deployment_type is DeploymentType.PUBLIC_API
    assert public.compliance_level is ComplianceLevel.L1_PUBLIC


def test_reg04_rejects_l3_confidential_on_public_api() -> None:
    """REG-04: Reject L3_CONFIDENTIAL model declared on public_api deployment."""
    with pytest.raises(ValidationError, match="L3_CONFIDENTIAL"):
        ModelRecord.model_validate(
            _base_model_dict(
                deployment_type="public_api",
                compliance_level="L3_CONFIDENTIAL",
            )
        )


def test_reg06_default_config_models_yaml_loads_cleanly() -> None:
    """REG-06: Repository default config/models.yaml parses and validates cleanly."""
    repo_root = Path(__file__).resolve().parents[2]
    models = load_models_config(repo_root / "config" / "models.yaml")
    assert len(models) == 1
    assert models[0].model_id == "qwen-14b-private"


def test_reg06_loader_rejects_missing_malformed_and_duplicate(tmp_path: Path) -> None:
    """REG-06: Loader raises RegistryConfigError for missing, malformed, or duplicate configs."""
    with pytest.raises(RegistryConfigError, match="not found"):
        load_models_config(tmp_path / "missing.yaml")

    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("models: [unclosed", encoding="utf-8")
    with pytest.raises(RegistryConfigError):
        load_models_config(bad_yaml)

    dup_yaml = tmp_path / "dup.yaml"
    dup_yaml.write_text(
        """
models:
  - model_id: same-id
    provider: vllm
    upstream_model: m1
    api_base: http://127.0.0.1:8000/v1
    context_window: 4096
    max_output_tokens: 1024
    quality_tier: 3
    baseline_ttft_ms: 200
    deployment_region: cn-local
    deployment_type: private_gpu
    compliance_level: L2_INTERNAL
  - model_id: same-id
    provider: vllm
    upstream_model: m2
    api_base: http://127.0.0.1:8001/v1
    context_window: 4096
    max_output_tokens: 1024
    quality_tier: 3
    baseline_ttft_ms: 200
    deployment_region: cn-local
    deployment_type: private_gpu
    compliance_level: L2_INTERNAL
""",
        encoding="utf-8",
    )
    with pytest.raises(RegistryConfigError, match="Duplicate model_id"):
        load_models_config(dup_yaml)
