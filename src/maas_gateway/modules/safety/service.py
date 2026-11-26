"""SafetyService orchestrating pluggable Pre-call and Post-call safety checkers (SAF-01~02)."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from maas_gateway.modules.adapters.schemas import ChatMessage
from maas_gateway.modules.safety.base import SafetyChecker, SafetyContext
from maas_gateway.modules.safety.injection import PromptInjectionChecker
from maas_gateway.modules.safety.moderation import ContentModerationChecker, ModerationHook
from maas_gateway.modules.safety.pii import PiiSafetyChecker, StreamPiiRestorer
from maas_gateway.modules.safety.schemas import SafetyEvent, SafetyPolicy


@dataclass(frozen=True)
class PreCallResult:
    """Aggregated outcome of Pre-call safety checks across all request messages."""

    messages: list[ChatMessage]
    context: SafetyContext
    blocked: bool = False
    block_reason: str | None = None
    events: tuple[SafetyEvent, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class PostCallResult:
    """Aggregated outcome of Post-call safety checks on model output text."""

    text: str
    blocked: bool = False
    block_reason: str | None = None
    events: tuple[SafetyEvent, ...] = field(default_factory=tuple)


class SafetyService:
    """Public entrypoint for tenant-scoped Pre-call and Post-call safety guardrails."""

    def __init__(
        self,
        checkers: Sequence[SafetyChecker] | None = None,
        *,
        moderation_hook: ModerationHook | None = None,
    ) -> None:
        self._checkers: list[SafetyChecker] = (
            list(checkers)
            if checkers is not None
            else [
                PromptInjectionChecker(),
                ContentModerationChecker(hook=moderation_hook),
                PiiSafetyChecker(),
            ]
        )

    def register_checker(self, checker: SafetyChecker) -> None:
        """Append a pluggable SafetyChecker to the pipeline."""
        self._checkers.append(checker)

    @staticmethod
    def parse_policy(raw_policy: dict[str, Any] | None) -> SafetyPolicy:
        """Validate and normalize a tenant's raw safety_policy JSON dict."""
        if not raw_policy:
            return SafetyPolicy()
        return SafetyPolicy.model_validate(raw_policy)

    async def _run_input_text(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> tuple[str, bool, str | None, list[SafetyEvent]]:
        current = text
        events: list[SafetyEvent] = []
        for checker in self._checkers:
            res = await checker.check_input(current, policy, context)
            events.extend(res.events)
            current = res.text
            if res.blocked:
                return current, True, res.block_reason, events
        return current, False, None, events

    async def run_pre_call(
        self,
        messages: list[ChatMessage],
        policy: SafetyPolicy,
    ) -> PreCallResult:
        """Execute all registered Pre-call checkers across chat messages."""
        context = SafetyContext()
        events: list[SafetyEvent] = []
        updated_messages: list[ChatMessage] = []

        for msg in messages:
            context.current_role = msg.role
            if isinstance(msg.content, str):
                new_text, blocked, reason, msg_events = await self._run_input_text(
                    msg.content,
                    policy,
                    context,
                )
                events.extend(msg_events)
                if blocked:
                    return PreCallResult(
                        messages=messages,
                        context=context,
                        blocked=True,
                        block_reason=reason,
                        events=tuple(events),
                    )
                if new_text != msg.content:
                    updated_messages.append(msg.model_copy(update={"content": new_text}))
                else:
                    updated_messages.append(msg)
            elif isinstance(msg.content, list):
                new_parts: list[dict[str, Any]] = []
                changed = False
                for part in msg.content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        new_text, blocked, reason, part_events = await self._run_input_text(
                            part["text"],
                            policy,
                            context,
                        )
                        events.extend(part_events)
                        if blocked:
                            return PreCallResult(
                                messages=messages,
                                context=context,
                                blocked=True,
                                block_reason=reason,
                                events=tuple(events),
                            )
                        if new_text != part["text"]:
                            changed = True
                            new_parts.append({**part, "text": new_text})
                        else:
                            new_parts.append(part)
                    else:
                        new_parts.append(part)
                updated_messages.append(
                    msg.model_copy(update={"content": new_parts}) if changed else msg
                )
            else:
                updated_messages.append(msg)

        return PreCallResult(
            messages=updated_messages,
            context=context,
            blocked=False,
            events=tuple(events),
        )

    async def run_post_call(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> PostCallResult:
        """Execute all registered Post-call checkers on non-streaming model output."""
        current = text
        events: list[SafetyEvent] = []
        for checker in self._checkers:
            res = await checker.check_output(current, policy, context)
            events.extend(res.events)
            current = res.text
            if res.blocked:
                return PostCallResult(
                    text=current,
                    blocked=True,
                    block_reason=res.block_reason,
                    events=tuple(events),
                )
        return PostCallResult(text=current, blocked=False, events=tuple(events))

    @staticmethod
    def create_stream_restorer(context: SafetyContext) -> StreamPiiRestorer:
        """Create a per-stream PII placeholder restorer bound to this request's context."""
        return StreamPiiRestorer(context.pii_map)
