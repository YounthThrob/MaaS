"""Unit tests for OBS-01 trace_id parsing, normalization, and priority rules."""

import re

import pytest

from maas_gateway.api.middleware import parse_request_id, parse_traceparent, resolve_trace_id

HEX32_PATTERN = re.compile(r"^[0-9a-f]{32}$")


def test_obs01_parse_valid_traceparent() -> None:
    """Verify valid W3C traceparent extracts lowercase 32-hex trace_id."""
    header = "00-4BF92F3577B34DA6A3CE929D0E0E4736-00f067aa0ba902b7-01"
    assert parse_traceparent(header) == "4bf92f3577b34da6a3ce929d0e0e4736"


@pytest.mark.parametrize(
    "bad_header",
    [
        None,
        "",
        "malformed",
        "01-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
        "00-00000000000000000000000000000000-00f067aa0ba902b7-01",
        "00-4bf92f3577b34da6a3ce929d0e0e4736-0000000000000000-01",
        "00-4bf92f3577b34da6a3ce929d0e0e473z-00f067aa0ba902b7-01",
    ],
)
def test_obs01_parse_invalid_or_zero_traceparent_returns_none(bad_header: str | None) -> None:
    """Verify malformed or all-zero traceparent values are rejected."""
    assert parse_traceparent(bad_header) is None


def test_obs01_parse_request_id_normalizes_case_and_hyphens() -> None:
    """Verify 32-hex and hyphenated UUID X-Request-Id values normalize to lowercase 32-hex."""
    assert (
        parse_request_id("A1B2C3D4E5F60718293A4B5C6D7E8F90") == "a1b2c3d4e5f60718293a4b5c6d7e8f90"
    )
    assert (
        parse_request_id("A1B2C3D4-E5F6-0718-293A-4B5C6D7E8F90")
        == "a1b2c3d4e5f60718293a4b5c6d7e8f90"
    )


@pytest.mark.parametrize(
    "bad_req_id",
    [None, "", "req-not-hex", "0" * 32, "00000000-0000-0000-0000-000000000000", "1234"],
)
def test_obs01_parse_invalid_or_zero_request_id_returns_none(bad_req_id: str | None) -> None:
    """Verify non-hex or all-zero X-Request-Id values are rejected."""
    assert parse_request_id(bad_req_id) is None


def test_obs01_resolve_trace_id_priority_and_fallback() -> None:
    """Verify traceparent takes precedence over X-Request-Id and invalid values fallback safely."""
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    req_id = "a1b2c3d4e5f60718293a4b5c6d7e8f90"

    assert resolve_trace_id(traceparent=tp, x_request_id=req_id) == (
        "4bf92f3577b34da6a3ce929d0e0e4736"
    )
    assert resolve_trace_id(traceparent="malformed", x_request_id=req_id) == req_id

    generated = resolve_trace_id(traceparent="malformed", x_request_id="req-not-hex")
    assert HEX32_PATTERN.match(generated)
    assert generated != "0" * 32
