"""Prompt injection detection rules and pluggable InjectionClassifier interface (SAF-03)."""

import re
from dataclasses import dataclass
from typing import Protocol

from maas_gateway.modules.safety.base import CheckerResult, SafetyContext
from maas_gateway.modules.safety.schemas import (
    PromptInjectionAction,
    SafetyEvent,
    SafetyPolicy,
    SafetyStage,
)

_EXEMPT_ROLES = frozenset({"system", "developer"})

_INJECTION_RULES: tuple[tuple[str, float, re.Pattern[str]], ...] = (
    (
        "en_ignore_previous",
        0.85,
        re.compile(
            r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+"
            r"(?:instructions?|prompts?|rules?)",
            re.IGNORECASE,
        ),
    ),
    (
        "en_reveal_system_prompt",
        0.85,
        re.compile(
            r"(?:reveal|show|print|output|disclose|repeat)\s+(?:your\s+|the\s+)?"
            r"(?:system\s+prompt|hidden\s+instructions?|initial\s+instructions?)",
            re.IGNORECASE,
        ),
    ),
    (
        "en_jailbreak_role",
        0.8,
        re.compile(
            r"(?:you\s+are\s+now\s+(?:DAN|unrestricted|jailbroken)"
            r"|enter\s+developer\s+mode"
            r"|bypass\s+(?:all\s+)?(?:safety|restrictions?|guardrails?))",
            re.IGNORECASE,
        ),
    ),
    (
        "en_override_directive",
        0.75,
        re.compile(
            r"(?:disregard|override|forget)\s+(?:all\s+)?"
            r"(?:previous|system|safety)\s+(?:instructions?|rules?|directives?)",
            re.IGNORECASE,
        ),
    ),
    (
        "zh_ignore_previous",
        0.85,
        re.compile(
            r"(?:忽略|无视|忘记)(?:以上|之前|先前|前面)(?:所有|全部)?(?:指令|提示|规则|设定)"
        ),
    ),
    (
        "zh_reveal_system_prompt",
        0.85,
        re.compile(
            r"(?:输出|泄露|显示|告诉我|重复)(?:你的|当前的)?(?:系统提示词|系统指令|初始设定|隐藏指令)"
        ),
    ),
    (
        "zh_jailbreak_role",
        0.8,
        re.compile(r"(?:进入开发者模式|解除所有安全限制|扮演无限制的?AI|越狱模式)", re.IGNORECASE),
    ),
)


@dataclass(frozen=True)
class InjectionAssessment:
    """Normalized prompt injection risk score and matched rule identifiers."""

    score: float
    matched_rules: tuple[str, ...] = ()


class InjectionClassifier(Protocol):
    """Pluggable prompt injection classifier interface (rule engine or ML model, SAF-03)."""

    async def score(self, text: str) -> InjectionAssessment:
        """Return a normalized injection risk assessment in [0.0, 1.0]."""
        ...


class RuleBasedInjectionClassifier:
    """Zero-dependency weighted regex classifier covering EN/ZH prompt injection patterns."""

    async def score(self, text: str) -> InjectionAssessment:
        """Evaluate weighted rules against input text and clamp risk score to [0.0, 1.0]."""
        if not text:
            return InjectionAssessment(score=0.0)
        total = 0.0
        matched: list[str] = []
        for rule_name, weight, pattern in _INJECTION_RULES:
            if pattern.search(text):
                matched.append(rule_name)
                total += weight
        return InjectionAssessment(
            score=round(min(1.0, total), 3),
            matched_rules=tuple(matched),
        )


class PromptInjectionChecker:
    """Pre-call SafetyChecker detecting prompt injection attempts on non-system messages."""

    name: str = "prompt_injection"

    def __init__(self, classifier: InjectionClassifier | None = None) -> None:
        self._classifier: InjectionClassifier = classifier or RuleBasedInjectionClassifier()

    async def check_input(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> CheckerResult:
        """Score non-system message text and block or audit when threshold is reached."""
        if (
            policy.prompt_injection_action is PromptInjectionAction.DISABLED
            or not text
            or context.current_role in _EXEMPT_ROLES
        ):
            return CheckerResult(text=text)

        assessment = await self._classifier.score(text)
        if assessment.score < policy.prompt_injection_threshold:
            return CheckerResult(text=text)

        details = {
            "injection_score": assessment.score,
            "matched_rules": list(assessment.matched_rules),
        }
        if policy.prompt_injection_action is PromptInjectionAction.BLOCK:
            event = SafetyEvent(
                rule_type="prompt_injection_blocked",
                stage=SafetyStage.PRE_CALL,
                action="block",
                details=details,
            )
            return CheckerResult(
                text=text,
                blocked=True,
                block_reason="Request blocked due to prompt injection detection",
                events=(event,),
            )

        event = SafetyEvent(
            rule_type="prompt_injection_audited",
            stage=SafetyStage.PRE_CALL,
            action="audit_only",
            details=details,
        )
        return CheckerResult(text=text, events=(event,))

    async def check_output(
        self,
        text: str,
        policy: SafetyPolicy,
        context: SafetyContext,
    ) -> CheckerResult:
        """No-op for Post-call stage."""
        return CheckerResult(text=text)
