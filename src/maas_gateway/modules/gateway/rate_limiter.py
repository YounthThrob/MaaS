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


_CHECK_AND_RESERVE_LUA = """
local rpm_key = KEYS[1]
local tpm_key = KEYS[2]
local now_ms = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local rpm_limit = tonumber(ARGV[3])
local tpm_limit = tonumber(ARGV[4])
local est_tokens = tonumber(ARGV[5])
local res_id = ARGV[6]
local cutoff = now_ms - window_ms

if rpm_limit > 0 then
    redis.call('ZREMRANGEBYSCORE', rpm_key, '-inf', cutoff)
    local rpm_count = redis.call('ZCARD', rpm_key)
    if rpm_count + 1 > rpm_limit then
        local oldest = redis.call('ZRANGE', rpm_key, 0, 0, 'WITHSCORES')
        local earliest = now_ms
        if oldest[2] then earliest = tonumber(oldest[2]) end
        local retry_ms = math.max(1000, (earliest + window_ms) - now_ms)
        return {0, retry_ms, 'rpm'}
    end
end

if tpm_limit > 0 then
    redis.call('ZREMRANGEBYSCORE', tpm_key, '-inf', cutoff)
    local entries = redis.call('ZRANGE', tpm_key, 0, -1, 'WITHSCORES')
    local current_tokens = 0
    local earliest = now_ms
    for i = 1, #entries, 2 do
        local member = entries[i]
        local score = tonumber(entries[i + 1])
        if i == 1 then earliest = score end
        local sep = string.find(member, ':', 1, true)
        if sep then
            current_tokens = current_tokens + (tonumber(string.sub(member, sep + 1)) or 0)
        end
    end
    if current_tokens + est_tokens > tpm_limit then
        local retry_ms = math.max(1000, (earliest + window_ms) - now_ms)
        return {0, retry_ms, 'tpm'}
    end
end

local ttl_ms = window_ms + 1000
if rpm_limit > 0 then
    redis.call('ZADD', rpm_key, now_ms, res_id)
    redis.call('PEXPIRE', rpm_key, ttl_ms)
end
if tpm_limit > 0 then
    redis.call('ZADD', tpm_key, now_ms, res_id .. ':' .. tostring(est_tokens))
    redis.call('PEXPIRE', tpm_key, ttl_ms)
end
return {1, 0, ''}
"""

_RECORD_USAGE_LUA = """
local tpm_key = KEYS[1]
local res_id = ARGV[1]
local actual_tokens = tonumber(ARGV[2])
local window_ms = tonumber(ARGV[3])
local prefix = res_id .. ':'
local entries = redis.call('ZRANGE', tpm_key, 0, -1, 'WITHSCORES')
for i = 1, #entries, 2 do
    local member = entries[i]
    if string.sub(member, 1, #prefix) == prefix then
        local score = tonumber(entries[i + 1])
        redis.call('ZREM', tpm_key, member)
        redis.call('ZADD', tpm_key, score, prefix .. tostring(actual_tokens))
        redis.call('PEXPIRE', tpm_key, window_ms + 1000)
        return 1
    end
end
return 0
"""

_RELEASE_RESERVATION_LUA = """
local tpm_key = KEYS[1]
local res_id = ARGV[1]
local prefix = res_id .. ':'
local entries = redis.call('ZRANGE', tpm_key, 0, -1)
for _, member in ipairs(entries) do
    if string.sub(member, 1, #prefix) == prefix then
        redis.call('ZREM', tpm_key, member)
        return 1
    end
end
return 0
"""


class RedisSlidingWindowRateLimiter:
    """Distributed Redis sliding-window RPM/TPM limiter using atomic Lua scripts (GW-04)."""

    def __init__(
        self,
        redis_client: Any,  # Any: redis.asyncio.Redis or fakeredis async client
        clock: Clock,
        *,
        window_seconds: int = 60,
        key_prefix: str = "maas:rl",
    ) -> None:
        self._redis = redis_client
        self._clock = clock
        self._window_seconds = window_seconds
        self._window_ms = window_seconds * 1000
        self._key_prefix = key_prefix
        self._fallback_lock = asyncio.Lock()

    def _keys(self, key_id: str) -> tuple[str, str]:
        return f"{self._key_prefix}:rpm:{key_id}", f"{self._key_prefix}:tpm:{key_id}"

    @staticmethod
    def _is_eval_unsupported(exc: Exception) -> bool:
        return "unknown command" in str(exc).lower() and "eval" in str(exc).lower()

    async def check_and_reserve(
        self,
        *,
        key_id: str,
        rpm_limit: int | None,
        tpm_limit: int | None,
        estimated_tokens: int,
    ) -> RateLimitDecision:
        """Atomically check RPM/TPM limits via Redis Lua and reserve capacity."""
        if rpm_limit is None and tpm_limit is None:
            return RateLimitDecision(allowed=True)

        now_ms = int(self._clock.now().timestamp() * 1000)
        reservation_id = uuid4().hex
        safe_est = max(0, estimated_tokens)
        rpm_key, tpm_key = self._keys(key_id)

        try:
            raw = await self._redis.eval(
                _CHECK_AND_RESERVE_LUA,
                2,
                rpm_key,
                tpm_key,
                now_ms,
                self._window_ms,
                rpm_limit or 0,
                tpm_limit or 0,
                safe_est,
                reservation_id,
            )
            allowed = int(raw[0]) == 1
            retry_ms = int(raw[1])
            limit_kind = raw[2].decode("utf-8") if isinstance(raw[2], bytes) else str(raw[2])
        except Exception as exc:
            if not self._is_eval_unsupported(exc):
                raise
            allowed, retry_ms, limit_kind = await self._check_and_reserve_no_lua(
                rpm_key=rpm_key,
                tpm_key=tpm_key,
                now_ms=now_ms,
                rpm_limit=rpm_limit,
                tpm_limit=tpm_limit,
                est_tokens=safe_est,
                reservation_id=reservation_id,
            )

        if not allowed:
            limit_type: Literal["rpm", "tpm"] = "tpm" if limit_kind == "tpm" else "rpm"
            return RateLimitDecision(
                allowed=False,
                retry_after=max(1, math.ceil(retry_ms / 1000.0)),
                limit_type=limit_type,
                limit=tpm_limit if limit_type == "tpm" else rpm_limit,
            )

        return RateLimitDecision(
            allowed=True,
            reservation=RateLimitReservation(
                key_id=key_id,
                reservation_id=reservation_id,
                estimated_tokens=safe_est,
            ),
        )

    async def _check_and_reserve_no_lua(
        self,
        *,
        rpm_key: str,
        tpm_key: str,
        now_ms: int,
        rpm_limit: int | None,
        tpm_limit: int | None,
        est_tokens: int,
        reservation_id: str,
    ) -> tuple[bool, int, str]:
        """Fallback ZSET implementation used only when fake Redis lacks Lua eval support."""
        cutoff = now_ms - self._window_ms
        async with self._fallback_lock:
            if rpm_limit is not None:
                await self._redis.zremrangebyscore(rpm_key, "-inf", cutoff)
                rpm_count = int(await self._redis.zcard(rpm_key))
                if rpm_count + 1 > rpm_limit:
                    oldest = await self._redis.zrange(rpm_key, 0, 0, withscores=True)
                    earliest = int(oldest[0][1]) if oldest else now_ms
                    return False, max(1000, (earliest + self._window_ms) - now_ms), "rpm"

            if tpm_limit is not None:
                await self._redis.zremrangebyscore(tpm_key, "-inf", cutoff)
                entries = await self._redis.zrange(tpm_key, 0, -1, withscores=True)
                current_tokens = 0
                earliest = now_ms
                for idx, (member, score) in enumerate(entries):
                    if idx == 0:
                        earliest = int(score)
                    member_str = (
                        member.decode("utf-8") if isinstance(member, bytes) else str(member)
                    )
                    _, _, tok_str = member_str.partition(":")
                    if tok_str.isdigit():
                        current_tokens += int(tok_str)
                if current_tokens + est_tokens > tpm_limit:
                    return False, max(1000, (earliest + self._window_ms) - now_ms), "tpm"

            ttl_ms = self._window_ms + 1000
            if rpm_limit is not None:
                await self._redis.zadd(rpm_key, {reservation_id: now_ms})
                await self._redis.pexpire(rpm_key, ttl_ms)
            if tpm_limit is not None:
                await self._redis.zadd(tpm_key, {f"{reservation_id}:{est_tokens}": now_ms})
                await self._redis.pexpire(tpm_key, ttl_ms)
            return True, 0, ""

    async def record_usage(
        self,
        *,
        key_id: str,
        reservation_id: str,
        actual_total_tokens: int,
    ) -> None:
        """Replace a reserved TPM entry with actual total token count in Redis."""
        _, tpm_key = self._keys(key_id)
        safe_tokens = max(0, actual_total_tokens)
        try:
            await self._redis.eval(
                _RECORD_USAGE_LUA,
                1,
                tpm_key,
                reservation_id,
                safe_tokens,
                self._window_ms,
            )
        except Exception as exc:
            if not self._is_eval_unsupported(exc):
                raise
            prefix = f"{reservation_id}:"
            async with self._fallback_lock:
                entries = await self._redis.zrange(tpm_key, 0, -1, withscores=True)
                for member, score in entries:
                    member_str = (
                        member.decode("utf-8") if isinstance(member, bytes) else str(member)
                    )
                    if member_str.startswith(prefix):
                        await self._redis.zrem(tpm_key, member)
                        await self._redis.zadd(tpm_key, {f"{prefix}{safe_tokens}": score})
                        await self._redis.pexpire(tpm_key, self._window_ms + 1000)
                        break

    async def release_reservation(
        self,
        *,
        key_id: str,
        reservation_id: str,
    ) -> None:
        """Remove a reserved TPM entry on upstream failure while retaining RPM count."""
        _, tpm_key = self._keys(key_id)
        try:
            await self._redis.eval(_RELEASE_RESERVATION_LUA, 1, tpm_key, reservation_id)
        except Exception as exc:
            if not self._is_eval_unsupported(exc):
                raise
            prefix = f"{reservation_id}:"
            async with self._fallback_lock:
                entries = await self._redis.zrange(tpm_key, 0, -1)
                for member in entries:
                    member_str = (
                        member.decode("utf-8") if isinstance(member, bytes) else str(member)
                    )
                    if member_str.startswith(prefix):
                        await self._redis.zrem(tpm_key, member)
                        break
