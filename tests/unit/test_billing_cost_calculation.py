"""Unit tests for pure-Decimal token cost calculation (BIL-01)."""

from decimal import Decimal

from maas_gateway.modules.billing import calculate_token_cost


def test_bil01_decimal_cost_precision() -> None:
    """BIL-01: Decimal cost calculation yields exact 8-decimal-place values without float drift."""
    costs = calculate_token_cost(
        prompt_tokens=1000,
        completion_tokens=500,
        input_price_per_1m=Decimal("10.00"),
        output_price_per_1m=Decimal("20.00"),
    )
    assert costs.input_cost == Decimal("0.01000000")
    assert costs.output_cost == Decimal("0.01000000")
    assert costs.total_cost == Decimal("0.02000000")

    # Fractional rounding check (ROUND_HALF_UP at 8th decimal place)
    tiny = calculate_token_cost(
        prompt_tokens=3,
        completion_tokens=7,
        input_price_per_1m=Decimal("0.33333333"),
        output_price_per_1m=Decimal("0.66666667"),
    )
    assert tiny.input_cost == Decimal("0.00000100")
    assert tiny.output_cost == Decimal("0.00000467")
    assert tiny.total_cost == Decimal("0.00000567")


def test_bil01_zero_price_private_gpu_cost() -> None:
    """BIL-01: Zero-priced private GPU models compute exact 0.00000000 Decimal cost."""
    costs = calculate_token_cost(
        prompt_tokens=2048,
        completion_tokens=1024,
        input_price_per_1m=Decimal("0"),
        output_price_per_1m=Decimal("0"),
    )
    assert costs.input_cost == Decimal("0.00000000")
    assert costs.output_cost == Decimal("0.00000000")
    assert costs.total_cost == Decimal("0.00000000")
