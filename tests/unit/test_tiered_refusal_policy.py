"""Unit tests for tiered refusal response builders and action summaries (SAF-05)."""

import json

import pytest

from maas_gateway.modules.safety import (
    SafetyEvent,
    SafetyStage,
    build_refusal_completion,
    iter_refusal_sse_frames,
    summarize_safety_action,
)


def test_saf05_build_refusal_completion_schema() -> None:
    """SAF-05: build_refusal_completion returns OpenAI-compatible content_filter response."""
    resp = build_refusal_completion(
        "qwen-14b",
        "抱歉，您的请求触发了安全策略。",
        trace_id="0123456789abcdef0123456789abcdef",
    )
    assert resp.object == "chat.completion"
    assert resp.model == "qwen-14b"
    assert resp.choices[0].message.role == "assistant"
    assert resp.choices[0].message.content == "抱歉，您的请求触发了安全策略。"
    assert resp.choices[0].finish_reason == "content_filter"
    assert resp.usage is not None
    assert resp.usage.total_tokens == 0


@pytest.mark.asyncio
async def test_saf05_iter_refusal_sse_frames() -> None:
    """SAF-05: iter_refusal_sse_frames emits content delta, content_filter finish, and [DONE]."""
    frames = [
        frame
        async for frame in iter_refusal_sse_frames(
            "qwen-14b",
            "Refused by policy.",
            trace_id="abcdef0123456789abcdef0123456789",
        )
    ]
    assert len(frames) == 3
    first = json.loads(frames[0][6:])
    second = json.loads(frames[1][6:])
    assert first["choices"][0]["delta"]["content"] == "Refused by policy."
    assert second["choices"][0]["finish_reason"] == "content_filter"
    assert frames[2] == "data: [DONE]\n\n"


def test_saf05_summarize_safety_action_precedence() -> None:
    """SAF-05: blocked > redacted > audited > None precedence."""
    audit = SafetyEvent(rule_type="r1", stage=SafetyStage.PRE_CALL, action="audit_only")
    redact = SafetyEvent(rule_type="r2", stage=SafetyStage.PRE_CALL, action="mask")
    block = SafetyEvent(rule_type="r3", stage=SafetyStage.PRE_CALL, action="block")

    assert summarize_safety_action([]) is None
    assert summarize_safety_action([audit]) == "audited"
    assert summarize_safety_action([audit, redact]) == "redacted"
    assert summarize_safety_action([audit, redact, block]) == "blocked"
    assert summarize_safety_action([], blocked=True) == "blocked"
