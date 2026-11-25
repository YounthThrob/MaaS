"""Zero-buffer SSE frame parser, encoder, and lightweight token estimator (ADP-06)."""

import json
from collections.abc import AsyncIterator, Sequence

from maas_gateway.core.errors import MaasError
from maas_gateway.modules.adapters.schemas import ChatMessage


def encode_sse_data(data: str) -> str:
    """Encode a single SSE data event frame terminated by a blank line."""
    return f"data: {data}\n\n"


def encode_sse_error(error: MaasError) -> str:
    """Encode a MaasError as a standard OpenAI error JSON SSE data frame."""
    payload = json.dumps(error.to_openai_error_payload(), separators=(",", ":"))
    return encode_sse_data(payload)


async def iter_sse_frames(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    """Yield decoded SSE event data payloads immediately on each blank-line delimiter.

    Ignores ':' comment/keepalive lines and non-data SSE fields.
    """
    data_lines: list[str] = []
    async for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if line == "":
            if data_lines:
                yield "\n".join(data_lines)
                data_lines = []
            continue
        if line.startswith(":"):
            continue
        if line.startswith("data:"):
            payload = line[5:]
            if payload.startswith(" "):
                payload = payload[1:]
            data_lines.append(payload)

    if data_lines:
        yield "\n".join(data_lines)


def estimate_tokens(text: str) -> int:
    """Estimate token count using a fast, deterministic 4-chars-per-token heuristic."""
    if not text:
        return 0
    return max(1, (len(text) + 3) // 4)


def estimate_tokens_from_char_count(char_count: int) -> int:
    """Estimate token count directly from accumulated character length."""
    if char_count <= 0:
        return 0
    return max(1, (char_count + 3) // 4)


def estimate_prompt_tokens(messages: Sequence[ChatMessage]) -> int:
    """Estimate prompt tokens across chat messages without blocking CPU."""
    total_chars = 0
    for msg in messages:
        if isinstance(msg.content, str):
            total_chars += len(msg.content)
        elif isinstance(msg.content, list):
            for part in msg.content:
                text_val = part.get("text")
                if isinstance(text_val, str):
                    total_chars += len(text_val)
    return estimate_tokens_from_char_count(total_chars)
