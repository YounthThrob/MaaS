"""Reasoning/thinking tag (<think>...</think>) & reasoning_content normalization (ADP-05)."""

import re
from typing import Any, Literal

ReasoningMode = Literal["separate", "strip", "passthrough"]

_OPEN_TAG = "<think>"
_CLOSE_TAG = "</think>"
_THINK_BLOCK_RE = re.compile(r"<think>(.*?)</think>", flags=re.DOTALL)


def _trailing_prefix_len(text: str, tag: str) -> int:
    """Return length of the longest suffix of text that is a proper prefix of tag."""
    max_check = min(len(text), len(tag) - 1)
    for size in range(max_check, 0, -1):
        if text.endswith(tag[:size]):
            return size
    return 0


def normalize_reasoning_message(
    message: dict[str, Any],  # Any: OpenAI message dict
    *,
    mode: ReasoningMode = "separate",
) -> dict[str, Any]:  # Any: normalized OpenAI message dict
    """Normalize non-streaming assistant message <think> tags and reasoning_content."""
    if mode == "passthrough":
        return message

    result = dict(message)
    raw_content = result.get("content")
    raw_reasoning = result.get("reasoning_content")
    extracted_parts: list[str] = []

    if isinstance(raw_reasoning, str) and raw_reasoning:
        extracted_parts.append(raw_reasoning)

    if isinstance(raw_content, str) and _OPEN_TAG in raw_content:
        matches = _THINK_BLOCK_RE.findall(raw_content)
        for chunk in matches:
            if chunk:
                extracted_parts.append(chunk)
        cleaned = _THINK_BLOCK_RE.sub("", raw_content).lstrip("\r\n")
        result["content"] = cleaned

    if mode == "strip":
        result.pop("reasoning_content", None)
    elif extracted_parts:
        result["reasoning_content"] = "\n".join(extracted_parts)

    return result


class ReasoningStreamParser:
    """Zero-buffer streaming state machine separating <think>...</think> across SSE chunks."""

    def __init__(self, mode: ReasoningMode = "separate") -> None:
        self._mode: ReasoningMode = mode
        self._in_think = False
        self._buffer = ""

    @property
    def mode(self) -> ReasoningMode:
        """Return active reasoning normalization mode."""
        return self._mode

    def feed(
        self,
        content: str | None,
        reasoning_content: str | None,
    ) -> tuple[str | None, str | None]:
        """Process one SSE delta and return (normalized_content, normalized_reasoning_content)."""
        if self._mode == "passthrough":
            return content, reasoning_content

        out_content_parts: list[str] = []
        out_reasoning_parts: list[str] = []

        if isinstance(reasoning_content, str) and reasoning_content:
            out_reasoning_parts.append(reasoning_content)

        if isinstance(content, str) and content:
            self._buffer += content
            while self._buffer:
                if not self._in_think:
                    idx = self._buffer.find(_OPEN_TAG)
                    if idx != -1:
                        if idx > 0:
                            out_content_parts.append(self._buffer[:idx])
                        self._buffer = self._buffer[idx + len(_OPEN_TAG) :]
                        self._in_think = True
                        continue
                    hold = _trailing_prefix_len(self._buffer, _OPEN_TAG)
                    emit_end = len(self._buffer) - hold
                    if emit_end > 0:
                        out_content_parts.append(self._buffer[:emit_end])
                        self._buffer = self._buffer[emit_end:]
                    break

                idx = self._buffer.find(_CLOSE_TAG)
                if idx != -1:
                    if idx > 0:
                        out_reasoning_parts.append(self._buffer[:idx])
                    self._buffer = self._buffer[idx + len(_CLOSE_TAG) :]
                    self._in_think = False
                    continue
                hold = _trailing_prefix_len(self._buffer, _CLOSE_TAG)
                emit_end = len(self._buffer) - hold
                if emit_end > 0:
                    out_reasoning_parts.append(self._buffer[:emit_end])
                    self._buffer = self._buffer[emit_end:]
                break

        out_content = "".join(out_content_parts) if out_content_parts else None
        out_reasoning = "".join(out_reasoning_parts) if out_reasoning_parts else None

        if self._mode == "strip":
            return out_content, None
        return out_content, out_reasoning

    def flush(self) -> tuple[str | None, str | None]:
        """Flush any remaining buffered partial-tag tail at stream completion."""
        if not self._buffer or self._mode == "passthrough":
            self._buffer = ""
            return None, None
        tail = self._buffer
        self._buffer = ""
        if self._in_think:
            return (None, None) if self._mode == "strip" else (None, tail)
        return tail, None
