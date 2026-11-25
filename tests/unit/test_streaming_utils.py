"""Unit tests for SSE frame parsing, error encoding, and heuristic token estimation (ADP-06)."""

import json
from collections.abc import AsyncIterator

from maas_gateway.core.errors import UpstreamTimeoutError
from maas_gateway.modules.adapters.schemas import ChatMessage
from maas_gateway.modules.adapters.streaming import (
    encode_sse_data,
    encode_sse_error,
    estimate_prompt_tokens,
    estimate_tokens,
    iter_sse_frames,
)


async def _aiter(items: list[str]) -> AsyncIterator[str]:
    for item in items:
        yield item


async def test_adp06_iter_sse_frames_parses_events_and_ignores_comments() -> None:
    """ADP-06: iter_sse_frames ignores ':' comments, splits on blank lines, handles [DONE]."""
    lines = [
        ": keep-alive",
        'data: {"id":"1"}',
        "",
        "data: line1",
        "data: line2",
        "",
        "data: [DONE]",
        "",
    ]
    frames = [frame async for frame in iter_sse_frames(_aiter(lines))]
    assert frames == ['{"id":"1"}', "line1\nline2", "[DONE]"]


def test_adp06_encode_sse_data_and_error() -> None:
    """ADP-06: SSE error encoder outputs standard OpenAI error JSON frame."""
    assert encode_sse_data("[DONE]") == "data: [DONE]\n\n"
    err_frame = encode_sse_error(UpstreamTimeoutError("Upstream timed out"))
    assert err_frame.startswith("data: ")
    assert err_frame.endswith("\n\n")
    parsed = json.loads(err_frame[len("data: ") :].strip())
    assert parsed == {
        "error": {
            "message": "Upstream timed out",
            "type": "api_error",
            "param": None,
            "code": "upstream_timeout",
        }
    }


def test_adp06_estimate_tokens_is_non_negative_and_deterministic() -> None:
    """ADP-06: Heuristic token estimator returns 0 for empty and stable positive ints."""
    assert estimate_tokens("") == 0
    assert estimate_tokens("a") == 1
    assert estimate_tokens("12345678") == 2
    prompt_est = estimate_prompt_tokens(
        [
            ChatMessage(role="user", content="Hello world!"),
            ChatMessage(role="user", content=[{"type": "text", "text": "More text"}]),
        ]
    )
    assert prompt_est > 0
