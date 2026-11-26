"""Local Aho-Corasick content moderation matcher and optional async HTTP Guardrail Hook (SAF-04)."""

from collections import deque
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from maas_gateway.core.logging import get_logger
from maas_gateway.modules.safety.base import CheckerResult, SafetyContext
from maas_gateway.modules.safety.schemas import (
    ContentModerationAction,
    ModerationCategory,
    SafetyEvent,
    SafetyPolicy,
    SafetyStage,
)

_EXEMPT_INPUT_ROLES = frozenset({"system", "developer"})
_REDACTED_PLACEHOLDER = "[CONTENT_REDACTED]"

# Safe built-in category triggers; enterprises supplement via tenant custom_blocked_words
_DEFAULT_LEXICON: dict[ModerationCategory, tuple[str, ...]] = {
    ModerationCategory.POLITICS: ("__banned_politics_term__",),
    ModerationCategory.PORN: ("__banned_adult_term__",),
    ModerationCategory.VIOLENCE: ("__banned_violence_term__", "制造爆炸物教程"),
    ModerationCategory.ILLEGAL: ("__banned_illegal_term__", "非法洗钱教程"),
    ModerationCategory.CUSTOM: (),
}


@dataclass
class _TrieNode:
    children: dict[str, int] = field(default_factory=dict)
    fail: int = 0
    outputs: list[tuple[int, str]] = field(default_factory=list)


class AhoCorasickMatcher:
    """Pure-Python O(N) case-insensitive Aho-Corasick multi-keyword matcher."""

    def __init__(self, entries: list[tuple[str, str]]) -> None:
        self._nodes: list[_TrieNode] = [_TrieNode()]
        for keyword, category in entries:
            normalized = keyword.strip().lower()
            if not normalized:
                continue
            node_idx = 0
            for ch in normalized:
                nxt = self._nodes[node_idx].children.get(ch)
                if nxt is None:
                    nxt = len(self._nodes)
                    self._nodes.append(_TrieNode())
                    self._nodes[node_idx].children[ch] = nxt
                node_idx = nxt
            self._nodes[node_idx].outputs.append((len(normalized), category))

        # Build failure links via BFS
        queue: deque[int] = deque()
        for child_idx in self._nodes[0].children.values():
            self._nodes[child_idx].fail = 0
            queue.append(child_idx)

        while queue:
            curr = queue.popleft()
            for ch, nxt in self._nodes[curr].children.items():
                queue.append(nxt)
                fail_state = self._nodes[curr].fail
                while fail_state != 0 and ch not in self._nodes[fail_state].children:
                    fail_state = self._nodes[fail_state].fail
                self._nodes[nxt].fail = self._nodes[fail_state].children.get(ch, 0)
                self._nodes[nxt].outputs.extend(self._nodes[self._nodes[nxt].fail].outputs)

    def find_all(self, text: str) -> list[tuple[int, int, str]]:
        """Return all matched (start, end, category) spans in text."""
        if not text or len(self._nodes) <= 1:
            return []
        lowered = text.lower()
        state = 0
        matches: list[tuple[int, int, str]] = []
        for idx, ch in enumerate(lowered):
            while state != 0 and ch not in self._nodes[state].children:
                state = self._nodes[state].fail
            state = self._nodes[state].children.get(ch, 0)
            for length, category in self._nodes[state].outputs:
                matches.append((idx - length + 1, idx + 1, category))
        return matches

    def redact(
        self,
        text: str,
        *,
        replacement: str = _REDACTED_PLACEHOLDER,
    ) -> tuple[str, set[str]]:
        """Replace all matched spans (merging overlaps) with replacement and return categories."""
        matches = self.find_all(text)
        if not matches:
            return text, set()
        categories = {cat for _, _, cat in matches}
        spans = sorted((start, end) for start, end, _ in matches)
        merged: list[tuple[int, int]] = []
        for start, end in spans:
            if merged and start <= merged[-1][1]:
                prev_start, prev_end = merged[-1]
                merged[-1] = (prev_start, max(prev_end, end))
            else:
                merged.append((start, end))
        parts: list[str] = []
        cursor = 0
        for start, end in merged:
            parts.append(text[cursor:start])
            parts.append(replacement)
            cursor = end
        parts.append(text[cursor:])
        return "".join(parts), categories


@dataclass(frozen=True)
class ModerationHookResult:
    """Result returned by an external or local asynchronous moderation hook."""

    flagged: bool
    categories: tuple[str, ...] = ()
    score: float = 0.0


class ModerationHook(Protocol):
    """Pluggable async guardrail moderation hook interface (SAF-04)."""

    async def moderate(self, *, stage: SafetyStage, text: str) -> ModerationHookResult:
        """Inspect text asynchronously and return moderation verdict."""
        ...


class HttpModerationHook:
    """Async HTTP guardrail hook reusing the gateway httpx.AsyncClient (SAF-04)."""

    def __init__(
        self,
        http_client: httpx.AsyncClient,
        url: str,
        *,
        timeout_seconds: float = 2.0,
        fail_open: bool = True,
    ) -> None:
        self._http_client = http_client
        self._url = url
        self._timeout = timeout_seconds
        self._fail_open = fail_open
        self._logger = get_logger("maas_gateway.safety.moderation")

    async def moderate(self, *, stage: SafetyStage, text: str) -> ModerationHookResult:
        """POST stage and text to external moderation hook with explicit timeout & fail policy."""
        try:
            resp = await self._http_client.post(
                self._url,
                json={"stage": stage.value, "text": text},
                timeout=self._timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError("Invalid moderation hook response payload")
            flagged = bool(data.get("flagged", False))
            raw_cats = data.get("categories", [])
            cats = tuple(str(c) for c in raw_cats) if isinstance(raw_cats, list) else ()
            score = float(data.get("score", 1.0 if flagged else 0.0))
            return ModerationHookResult(flagged=flagged, categories=cats, score=score)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            self._logger.warning(
                "moderation_hook_failed",
                stage=stage.value,
                fail_open=self._fail_open,
                exc_type=type(exc).__name__,
            )
            if self._fail_open:
                return ModerationHookResult(flagged=False)
            return ModerationHookResult(
                flagged=True,
                categories=("hook_unavailable",),
                score=1.0,
            )


class ContentModerationChecker:
    """Pre-call and Post-call content moderation checker combining AC matcher and HTTP hook."""

    name: str = "content_moderation"

    def __init__(
        self,
        hook: ModerationHook | None = None,
        lexicon: dict[ModerationCategory, tuple[str, ...]] | None = None,
    ) -> None:
        self._hook = hook
        self._lexicon = lexicon if lexicon is not None else _DEFAULT_LEXICON
        self._matcher_cache: dict[tuple[frozenset[str], tuple[str, ...]], AhoCorasickMatcher] = {}

    def _get_matcher(self, policy: SafetyPolicy) -> AhoCorasickMatcher:
        cats_key = frozenset(c.value for c in policy.content_moderation_categories)
        custom_key = tuple(w.strip().lower() for w in policy.custom_blocked_words if w.strip())
        cache_key = (cats_key, custom_key)
        cached = self._matcher_cache.get(cache_key)
        if cached is not None:
            return cached

        entries: list[tuple[str, str]] = []
        for cat in policy.content_moderation_categories:
            for word in self._lexicon.get(cat, ()):
                entries.append((word, cat.value))
        for word in custom_key:
            entries.append((word, ModerationCategory.CUSTOM.value))
        matcher = AhoCorasickMatcher(entries)
        self._matcher_cache[cache_key] = matcher
        return matcher

    async def _moderate(
        self,
        text: str,
        policy: SafetyPolicy,
        *,
        stage: SafetyStage,
    ) -> CheckerResult:
        if policy.content_moderation_action is ContentModerationAction.DISABLED or not text:
            return CheckerResult(text=text)

        matcher = self._get_matcher(policy)
        redacted_text, local_categories = matcher.redact(text)
        matched_categories: set[str] = set(local_categories)
        sources: list[str] = []
        if local_categories:
            sources.append("local_lexicon")

        hook_flagged = False
        if self._hook is not None:
            hook_res = await self._hook.moderate(stage=stage, text=text)
            if hook_res.flagged:
                hook_flagged = True
                sources.append("http_hook")
                matched_categories.update(hook_res.categories or ("external_flagged",))

        if not matched_categories and not hook_flagged:
            return CheckerResult(text=text)

        action = policy.content_moderation_action
        details = {
            "categories": sorted(matched_categories),
            "sources": sources,
        }
        if action is ContentModerationAction.BLOCK:
            event = SafetyEvent(
                rule_type="content_moderation_blocked",
                stage=stage,
                action="block",
                details=details,
            )
            return CheckerResult(
                text=text,
                blocked=True,
                block_reason="Content blocked by safety moderation policy",
                events=(event,),
            )
        if action is ContentModerationAction.REDACT:
            final_text = redacted_text if local_categories else _REDACTED_PLACEHOLDER
            event = SafetyEvent(
                rule_type="content_moderation_redacted",
                stage=stage,
                action="redact",
                details=details,
            )
            return CheckerResult(text=final_text, events=(event,))

        event = SafetyEvent(
            rule_type="content_moderation_audited",
            stage=stage,
            action="audit_only",
            details=details,
        )
        return CheckerResult(text=text, events=(event,))

    async def check_input(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> CheckerResult:
        """Inspect non-system input text in Pre-call stage."""
        if context.current_role in _EXEMPT_INPUT_ROLES:
            return CheckerResult(text=text)
        return await self._moderate(text, policy, stage=SafetyStage.PRE_CALL)

    async def check_output(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> CheckerResult:
        """Inspect model output text in Post-call stage."""
        return await self._moderate(text, policy, stage=SafetyStage.POST_CALL)
