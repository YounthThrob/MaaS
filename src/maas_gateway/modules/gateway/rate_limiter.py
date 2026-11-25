"""Pluggable RateLimiter protocol, in-memory sliding window implementation, and token estimator."""

import asyncio
import json
import math
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol
from uuid import uuid4

from maas_gateway.core.clock import Clock


@dataclass(frozen=True)
class RateLimitReservation:
    """Represents a reserved RPM/TPM slot for an in-flight request."""

    key_id: str
    reservation_id: str
    estimated_tokens: int


@dataclass(frozen=True)
class RateLimitDecision:
    """Outcome of an atomic RPM/TPM pre-check and reservation attempt."""

    allowed: bool
    retry_after: int | None = None
    limit_type: Literal["rpm", "tpm"] | None = None
    limit: int | None = None
    reservation: RateLimitReservation | None = None


class RateLimiter(Protocol):
    """Async pluggable rate limiter interface (memory in Phase 1, Redis Lua in Phase 3)."""

    async def check_and_reserve(
        self,
        *,
        key_id: str,
        rpm_limit: int | None,
        tpm_limit: int | None,
        estimated_tokens: int,
    ) -> RateLimitDecision:
        """Atomically check RPM and TPM limits and reserve capacity if allowed."""
        ...

    async def record_usage(
        self,
        *,
        key_id: str,
        reservation_id: str,
        actual_total_tokens: int,
    ) -> None:
        """Replace a reserved TPM entry with actual or heuristic total tokens after completion."""
        ...

    async def release_reservation(
        self,
        *,
        key_id: str,
        reservation_id: str,
    ) -> None:
        """Release a TPM reservation on upstream failure while retaining RPM accounting."""
        ...


def estimate_text_tokens(text: str) -> int:
    """Estimate token count from text (0.25 token/ASCII char, 0.75 token/non-ASCII char)."""
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_chars = len(text) - ascii_chars
    return max(1, math.ceil(ascii_chars * 0.25 + non_ascii_chars * 0.75))


def estimate_request_tokens(
    messages: Sequence[Any],  # Any: ChatMessage or dict-like message objects
    tools: Sequence[Any] | None = None,  # Any: optional OpenAI tool definitions
) -> int:
    """Estimate input prompt tokens across chat messages and optional tool definitions."""
    total_tokens = 0
    for msg in messages:
        content = msg.get("content") if isinstance(msg, dict) else getattr(msg, "content", None)
        if isinstance(content, str):
            total_tokens += estimate_text_tokens(content)
        elif isinstance(content, list):
            for part in content:
                if isinstance(part, dict):
                    text_val = part.get("text")
                    if isinstance(text_val, str):
                        total_tokens += estimate_text_tokens(text_val)
    if tools:
        try:
            serialized = json.dumps(tools, ensure_ascii=False, separators=(",", ":"))
        except (TypeError, ValueError):
            serialized = str(tools)
        total_tokens += estimate_text_tokens(serialized)
    return max(1, total_tokens)


@dataclass
class _KeyBucket:
    rpm_entries: deque[float] = field(default_factory=deque)
    tpm_entries: deque[tuple[float, int, str]] = field(default_factory=deque)


class InMemorySlidingWindowRateLimiter:
    """Process-local exact 60-second sliding window log rate limiter backed by injectable Clock."""

    def __init__(
        self,
        clock: Clock,
        *,
        window_seconds: int = 60,
        max_buckets: int = 10000,
    ) -> None:
        self._clock = clock
        self._window_seconds = window_seconds
        self._max_buckets = max_buckets
        self._buckets: dict[str, _KeyBucket] = {}
        self._lock = asyncio.Lock()

    def _prune_bucket(self, bucket: _KeyBucket, cutoff: float) -> None:
        while bucket.rpm_entries and bucket.rpm_entries[0] <= cutoff:
            bucket.rpm_entries.popleft()
        while bucket.tpm_entries and bucket.tpm_entries[0][0] <= cutoff:
            bucket.tpm_entries.popleft()

    def _evict_empty_buckets_if_needed(self, cutoff: float) -> None:
        if len(self._buckets) <= self._max_buckets:
            return
        empty_keys: list[str] = []
        for k, bucket in self._buckets.items():
            self._prune_bucket(bucket, cutoff)
            if not bucket.rpm_entries and not bucket.tpm_entries:
                empty_keys.append(k)
        for k in empty_keys:
            self._buckets.pop(k, None)

    async def check_and_reserve(
        self,
        *,
        key_id: str,
        rpm_limit: int | None,
        tpm_limit: int | None,
        estimated_tokens: int,
    ) -> RateLimitDecision:
        """Atomically check RPM and TPM limits and record reservation only when both pass."""
        if rpm_limit is None and tpm_limit is None:
            return RateLimitDecision(allowed=True)

        now = self._clock.now().timestamp()
        cutoff = now - self._window_seconds

        async with self._lock:
            self._evict_empty_buckets_if_needed(cutoff)
            bucket = self._buckets.setdefault(key_id, _KeyBucket())
            self._prune_bucket(bucket, cutoff)

            if rpm_limit is not None and len(bucket.rpm_entries) + 1 > rpm_limit:
                earliest = bucket.rpm_entries[0] if bucket.rpm_entries else now
                retry_after = max(1, math.ceil((earliest + self._window_seconds) - now))
                return RateLimitDecision(
                    allowed=False,
                    retry_after=retry_after,
                    limit_type="rpm",
                    limit=rpm_limit,
                )

            if tpm_limit is not None:
                current_tokens = sum(entry[1] for entry in bucket.tpm_entries)
                if current_tokens + estimated_tokens > tpm_limit:
                    earliest = bucket.tpm_entries[0][0] if bucket.tpm_entries else now
                    retry_after = max(1, math.ceil((earliest + self._window_seconds) - now))
                    return RateLimitDecision(
                        allowed=False,
                        retry_after=retry_after,
                        limit_type="tpm",
                        limit=tpm_limit,
                    )

            reservation_id = uuid4().hex
            if rpm_limit is not None:
                bucket.rpm_entries.append(now)
            if tpm_limit is not None:
                bucket.tpm_entries.append((now, max(0, estimated_tokens), reservation_id))

            return RateLimitDecision(
                allowed=True,
                reservation=RateLimitReservation(
                    key_id=key_id,
                    reservation_id=reservation_id,
                    estimated_tokens=max(0, estimated_tokens),
                ),
            )

    async def record_usage(
        self,
        *,
        key_id: str,
        reservation_id: str,
        actual_total_tokens: int,
    ) -> None:
        """Update the reserved TPM entry with actual total token count."""
        async with self._lock:
            bucket = self._buckets.get(key_id)
            if bucket is None:
                return
            updated: deque[tuple[float, int, str]] = deque()
            for ts, tokens, res_id in bucket.tpm_entries:
                if res_id == reservation_id:
                    updated.append((ts, max(0, actual_total_tokens), res_id))
                else:
                    updated.append((ts, tokens, res_id))
            bucket.tpm_entries = updated

    async def release_reservation(
        self,
        *,
        key_id: str,
        reservation_id: str,
    ) -> None:
        """Remove a reserved TPM entry on upstream failure without touching RPM count."""
        async with self._lock:
            bucket = self._buckets.get(key_id)
            if bucket is None:
                return
            bucket.tpm_entries = deque(
                entry for entry in bucket.tpm_entries if entry[2] != reservation_id
            )
