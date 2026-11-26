"""Tiered refusal response builders for strict and chat_compatible safety modes (SAF-05)."""

import json
import time
from collections.abc import AsyncIterator, Sequence

from maas_gateway.modules.adapters.schemas import (
    ChatChoice,
    ChatCompletionResponse,
    ChatMessage,
    UsageInfo,
)
from maas_gateway.modules.safety.schemas import SafetyEvent


def build_refusal_completion(
    model: str,
    refusal_message: str,
    *,
    trace_id: str,
) -> ChatCompletionResponse:
    """Build an OpenAI-compatible HTTP 200 chat completion carrying the safety refusal message."""
    return ChatCompletionResponse(
        id=f"chatcmpl-safety-{trace_id[:16]}",
        object="chat.completion",
        created=int(time.time()),
        model=model,
        choices=[
            ChatChoice(
                index=0,
                message=ChatMessage(role="assistant", content=refusal_message),
                finish_reason="content_filter",
            )
        ],
        usage=UsageInfo(prompt_tokens=0, completion_tokens=0, total_tokens=0),
    )


async def iter_refusal_sse_frames(
    model: str,
    refusal_message: str,
    *,
    trace_id: str,
) -> AsyncIterator[str]:
    """Yield OpenAI-compatible SSE frames delivering a safety refusal and [DONE]."""
    chunk_id = f"chatcmpl-safety-{trace_id[:16]}"
    created = int(time.time())
    first_chunk = {
        "id": chunk_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": {"role": "assistant", "content": refusal_message},
                "finish_reason": None,
            }
        ],
    }
    final_chunk = {
        "id": chunk_id,
        "object": "chat.completion.chunk",
        "created": created,
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": {},
                "finish_reason": "content_filter",
            }
        ],
    }
    yield f"data: {json.dumps(first_chunk, ensure_ascii=False, separators=(',', ':'))}\n\n"
    yield f"data: {json.dumps(final_chunk, ensure_ascii=False, separators=(',', ':'))}\n\n"
    yield "data: [DONE]\n\n"


def summarize_safety_action(
    events: Sequence[SafetyEvent],
    *,
    blocked: bool = False,
) -> str | None:
    """Summarize the highest-severity safety action for X-Maas-Safety-Action header."""
    if blocked or any(e.action == "block" for e in events):
        return "blocked"
    if any(e.action in {"mask", "pseudonymize", "redact"} for e in events):
        return "redacted"
    if any(e.action == "audit_only" for e in events):
        return "audited"
    return None
