"""Pydantic v2 DTOs and enums for the Safety Layer (SAF-01~05)."""

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class PiiAction(str, Enum):
    """Action applied when PII is detected in request messages (SAF-02)."""

    DISABLED = "disabled"
    MASK = "mask"
    PSEUDONYMIZE = "pseudonymize"
    BLOCK = "block"


class PromptInjectionAction(str, Enum):
    """Action applied when prompt injection risk exceeds threshold (SAF-03)."""

    DISABLED = "disabled"
    BLOCK = "block"
    AUDIT_ONLY = "audit_only"


class ContentModerationAction(str, Enum):
    """Action applied when disallowed content is detected (SAF-04)."""

    DISABLED = "disabled"
    BLOCK = "block"
    REDACT = "redact"
    AUDIT_ONLY = "audit_only"


class ModerationCategory(str, Enum):
    """Content safety moderation categories (SAF-04)."""

    POLITICS = "politics"
    PORN = "porn"
    VIOLENCE = "violence"
    ILLEGAL = "illegal"
    CUSTOM = "custom"


class PiiType(str, Enum):
    """Supported Chinese and general PII entity categories (SAF-02)."""

    PHONE = "phone"
    ID_CARD = "id_card"
    BANK_CARD = "bank_card"
    EMAIL = "email"
    IPV4 = "ipv4"


class SafetyStage(str, Enum):
    """Pipeline stage where a safety check executes (SAF-01)."""

    PRE_CALL = "pre_call"
    POST_CALL = "post_call"


class RefusalMode(str, Enum):
    """Delivery mode when a safety rule blocks a request or response (SAF-05)."""

    STRICT = "strict"
    CHAT_COMPATIBLE = "chat_compatible"


class SafetyPolicy(BaseModel):
    """Per-tenant safety guardrails configuration persisted in tenants.safety_policy."""

    model_config = ConfigDict(extra="allow")

    pii_action: PiiAction = PiiAction.DISABLED
    pii_types: list[PiiType] = Field(
        default_factory=lambda: [
            PiiType.PHONE,
            PiiType.ID_CARD,
            PiiType.BANK_CARD,
            PiiType.EMAIL,
            PiiType.IPV4,
        ]
    )
    prompt_injection_action: PromptInjectionAction = PromptInjectionAction.DISABLED
    prompt_injection_threshold: float = Field(default=0.7, ge=0.0, le=1.0)
    content_moderation_action: ContentModerationAction = ContentModerationAction.DISABLED
    content_moderation_categories: list[ModerationCategory] = Field(
        default_factory=lambda: [
            ModerationCategory.POLITICS,
            ModerationCategory.PORN,
            ModerationCategory.VIOLENCE,
            ModerationCategory.ILLEGAL,
            ModerationCategory.CUSTOM,
        ]
    )
    custom_blocked_words: list[str] = Field(default_factory=list)
    refusal_mode: RefusalMode = RefusalMode.STRICT
    refusal_message: str = Field(
        default="I'm sorry, I cannot assist with that request due to safety policy.",
        min_length=1,
        max_length=1000,
    )


class SafetyEvent(BaseModel):
    """Structured audit event emitted by safety checkers (never contains plaintext PII)."""

    model_config = ConfigDict(frozen=True)

    rule_type: str
    stage: SafetyStage
    action: str
    details: dict[str, Any] = Field(default_factory=dict)  # Any: safe aggregate metadata
