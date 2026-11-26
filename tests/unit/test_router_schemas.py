"""Unit tests for route intent header parsing and validation (RTR-02)."""

import pytest

from maas_gateway.core.errors import InvalidRouteHeaderError
from maas_gateway.modules.registry import ComplianceLevel
from maas_gateway.modules.router import RouteScene, RouteSLA, parse_route_intent


def test_rtr02_valid_route_headers_parsed() -> None:
    """RTR-02: valid X-Maas-Scene/SLA/Compliance headers parse cleanly with L1_PUBLIC default."""
    default_intent = parse_route_intent()
    assert default_intent.scene is None
    assert default_intent.sla is None
    assert default_intent.compliance is ComplianceLevel.L1_PUBLIC

    full_intent = parse_route_intent(
        scene=" coding ",
        sla="LOW_COST",
        compliance="L3_CONFIDENTIAL",
    )
    assert full_intent.scene is RouteScene.CODING
    assert full_intent.sla is RouteSLA.LOW_COST
    assert full_intent.compliance is ComplianceLevel.L3_CONFIDENTIAL


@pytest.mark.parametrize(
    ("kwargs", "expected_param"),
    [
        ({"scene": "unknown_scene"}, "X-Maas-Scene"),
        ({"sla": "ultra_fast"}, "X-Maas-SLA"),
        ({"compliance": "L9_TOP_SECRET"}, "X-Maas-Compliance"),
    ],
)
def test_rtr02_invalid_route_headers_raise_400(
    kwargs: dict[str, str],
    expected_param: str,
) -> None:
    """RTR-02: invalid header values raise 400 InvalidRouteHeaderError."""
    with pytest.raises(InvalidRouteHeaderError) as exc_info:
        parse_route_intent(**kwargs)
    assert exc_info.value.http_status == 400
    assert exc_info.value.code == "invalid_route_header"
    assert exc_info.value.param == expected_param
