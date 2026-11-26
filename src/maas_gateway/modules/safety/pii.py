"""Chinese PII recognizer, redactor, and zero-buffer streaming restorer (SAF-02)."""

import json
import re

from maas_gateway.modules.safety.base import CheckerResult, SafetyContext
from maas_gateway.modules.safety.schemas import (
    PiiAction,
    PiiType,
    SafetyEvent,
    SafetyPolicy,
    SafetyStage,
)

# Ordered from most specific / longest to shorter patterns to avoid overlaps
_PII_PATTERNS: tuple[tuple[PiiType, re.Pattern[str]], ...] = (
    (
        PiiType.EMAIL,
        re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    ),
    (
        PiiType.ID_CARD,
        re.compile(
            r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
        ),
    ),
    (
        PiiType.BANK_CARD,
        re.compile(r"(?<!\d)\d{16,19}(?!\d)"),
    ),
    (
        PiiType.PHONE,
        re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),
    ),
    (
        PiiType.IPV4,
        re.compile(
            r"(?<!\d)(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?!\d)"
        ),
    ),
)

_PLACEHOLDER_PREFIX = "[PII_"


def _passes_luhn(digits: str) -> bool:
    """Validate a numeric string with the Luhn checksum algorithm."""
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        num = ord(ch) - 48
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num
    return total % 10 == 0


def mask_pii_value(pii_type: PiiType, value: str) -> str:
    """Produce a one-way masked representation of a detected PII entity."""
    if pii_type is PiiType.PHONE:
        return f"{value[:3]}****{value[-4:]}"
    if pii_type is PiiType.ID_CARD:
        return f"{value[:3]}{'*' * 11}{value[-4:]}"
    if pii_type is PiiType.BANK_CARD:
        return f"{'*' * (len(value) - 4)}{value[-4:]}"
    if pii_type is PiiType.EMAIL:
        local, domain = value.split("@", 1)
        return f"{local[0]}***@{domain}"
    # IPV4
    parts = value.split(".")
    return f"{parts[0]}.{parts[1]}.*.*"


def _get_or_create_placeholder(pii_type: PiiType, value: str, context: SafetyContext) -> str:
    existing = context.reverse_pii_map.get(value)
    if existing is not None:
        return existing
    count = context.pii_counters.get(pii_type.value, 0) + 1
    context.pii_counters[pii_type.value] = count
    placeholder = f"[PII_{pii_type.value.upper()}_{count}]"
    context.pii_map[placeholder] = value
    context.reverse_pii_map[value] = placeholder
    return placeholder


def restore_pii_placeholders(text: str, pii_map: dict[str, str]) -> str:
    """Restore reversible [PII_*] placeholders back to original values."""
    if not text or not pii_map:
        return text
    restored = text
    for placeholder, original in pii_map.items():
        if placeholder in restored:
            restored = restored.replace(placeholder, original)
    return restored


class StreamPiiRestorer:
    """Streaming placeholder restorer with minimal tail buffering only on potential '[' prefixes."""

    def __init__(self, pii_map: dict[str, str]) -> None:
        self._pii_map = pii_map
        self._max_len = max((len(k) for k in pii_map), default=0)
        self._buffer = ""

    @property
    def active(self) -> bool:
        """Whether there are any placeholders to restore for this stream."""
        return bool(self._pii_map)

    def feed(self, chunk: str) -> str:
        """Process an incoming text delta and emit safe restored text immediately."""
        if not self._pii_map or not chunk:
            return chunk
        text = self._buffer + chunk
        self._buffer = ""
        text = restore_pii_placeholders(text, self._pii_map)

        # Hold only a trailing slice if it could be an incomplete placeholder prefix
        last_bracket = text.rfind("[")
        if last_bracket != -1:
            tail = text[last_bracket:]
            if len(tail) < self._max_len and any(key.startswith(tail) for key in self._pii_map):
                self._buffer = tail
                return text[:last_bracket]
        return text

    def flush(self) -> str:
        """Flush any remaining buffered text at stream completion."""
        if not self._buffer:
            return ""
        remaining = restore_pii_placeholders(self._buffer, self._pii_map)
        self._buffer = ""
        return remaining


def restore_sse_frame_pii(sse_frame: str, restorer: StreamPiiRestorer) -> str:
    """Apply StreamPiiRestorer to delta.content inside an SSE data frame."""
    if not restorer.active or not sse_frame.startswith("data: "):
        return sse_frame
    payload_str = sse_frame[6:].strip()
    if payload_str == "[DONE]":
        return sse_frame
    try:
        payload = json.loads(payload_str)
    except ValueError:
        return sse_frame
    if not isinstance(payload, dict):
        return sse_frame
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return sse_frame

    modified = False
    for choice in choices:
        if not isinstance(choice, dict):
            continue
        delta = choice.get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("content"), str):
            new_content = restorer.feed(delta["content"])
            if new_content != delta["content"]:
                delta["content"] = new_content
                modified = True
    if not modified:
        return sse_frame
    return f"data: {json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}\n\n"


class PiiSafetyChecker:
    """Built-in Chinese PII detector supporting mask, pseudonymize, and block actions (SAF-02)."""

    name: str = "pii"

    async def check_input(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> CheckerResult:
        """Detect PII in input text and apply mask, pseudonymize, or block action."""
        if policy.pii_action is PiiAction.DISABLED or not text or not policy.pii_types:
            return CheckerResult(text=text)

        enabled_types = set(policy.pii_types)
        detected_counts: dict[str, int] = {}
        current = text

        for pii_type, pattern in _PII_PATTERNS:
            if pii_type not in enabled_types:
                continue

            def _replace(match: re.Match[str], current_type: PiiType = pii_type) -> str:
                raw = match.group(0)
                if current_type is PiiType.BANK_CARD and not _passes_luhn(raw):
                    return raw
                detected_counts[current_type.value] = detected_counts.get(current_type.value, 0) + 1
                if policy.pii_action is PiiAction.MASK:
                    return mask_pii_value(current_type, raw)
                if policy.pii_action is PiiAction.PSEUDONYMIZE:
                    return _get_or_create_placeholder(current_type, raw, context)
                return raw

            current = pattern.sub(_replace, current)

        if not detected_counts:
            return CheckerResult(text=text)

        if policy.pii_action is PiiAction.BLOCK:
            event = SafetyEvent(
                rule_type="pii_blocked",
                stage=SafetyStage.PRE_CALL,
                action="block",
                details={"entities": detected_counts},
            )
            return CheckerResult(
                text=text,
                blocked=True,
                block_reason="Request blocked because it contains sensitive PII",
                events=(event,),
            )

        action_name = policy.pii_action.value
        event = SafetyEvent(
            rule_type=f"pii_{action_name}",
            stage=SafetyStage.PRE_CALL,
            action=action_name,
            details={"entities": detected_counts},
        )
        return CheckerResult(text=current, events=(event,))

    async def check_output(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> CheckerResult:
        """Restore reversible PII placeholders in upstream output when pseudonymize is active."""
        if policy.pii_action is PiiAction.PSEUDONYMIZE and context.pii_map and text:
            restored = restore_pii_placeholders(text, context.pii_map)
            return CheckerResult(text=restored)
        return CheckerResult(text=text)
