"""Pluggable SafetyChecker protocol and per-request SafetyContext (SAF-01)."""

from dataclasses import dataclass, field
from typing import Protocol

from maas_gateway.modules.safety.schemas import SafetyEvent, SafetyPolicy


@dataclass
class SafetyContext:
    """Mutable per-request state shared between Pre-call and Post-call safety stages."""

    pii_map: dict[str, str] = field(default_factory=dict)
    reverse_pii_map: dict[str, str] = field(default_factory=dict)
    pii_counters: dict[str, int] = field(default_factory=dict)
    current_role: str = "user"


@dataclass(frozen=True)
class CheckerResult:
    """Result returned by a single SafetyChecker invocation."""

    text: str
    blocked: bool = False
    block_reason: str | None = None
    events: tuple[SafetyEvent, ...] = ()


class SafetyChecker(Protocol):
    """Pluggable safety checker interface for Pre-call and Post-call stages (SAF-01)."""

    name: str

    async def check_input(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> CheckerResult:
        """Inspect and optionally transform input text before upstream inference."""
        ...

    async def check_output(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> CheckerResult:
        """Inspect and optionally transform output text before returning to the client."""
        ...
