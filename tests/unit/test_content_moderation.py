"""Unit tests for Aho-Corasick content moderation and async HTTP Guardrail Hook (SAF-04)."""

import httpx
import pytest
import respx

from maas_gateway.modules.adapters.schemas import ChatMessage
from maas_gateway.modules.safety import (
    AhoCorasickMatcher,
    ContentModerationAction,
    ContentModerationChecker,
    HttpModerationHook,
    SafetyContext,
    SafetyPolicy,
    SafetyService,
)


def test_saf04_aho_corasick_multi_keyword_and_overlap_redaction() -> None:
    """SAF-04: Aho-Corasick matcher finds overlapping keywords case-insensitively and redacts."""
    matcher = AhoCorasickMatcher(
        [("badword", "illegal"), ("word", "custom"), ("违禁词", "violence")]
    )
    redacted, cats = matcher.redact("这里有 BadWord 和 违禁词 需要处理")
    assert redacted == "这里有 [CONTENT_REDACTED] 和 [CONTENT_REDACTED] 需要处理"
    assert cats == {"illegal", "custom", "violence"}


@pytest.mark.asyncio
async def test_saf04_local_moderation_block_and_post_call_redact() -> None:
    """SAF-04: Pre-call blocks disallowed keyword without leaking word; Post-call redacts."""
    service = SafetyService()
    block_policy = SafetyPolicy(
        content_moderation_action=ContentModerationAction.BLOCK,
        custom_blocked_words=["secret_banned_phrase"],
    )
    pre = await service.run_pre_call(
        [ChatMessage(role="user", content="请帮我生成 secret_banned_phrase 内容")],
        block_policy,
    )
    assert pre.blocked is True
    assert pre.events[0].rule_type == "content_moderation_blocked"
    assert "custom" in pre.events[0].details["categories"]
    assert "secret_banned_phrase" not in str(pre.events[0].model_dump())

    redact_policy = SafetyPolicy(
        content_moderation_action=ContentModerationAction.REDACT,
        custom_blocked_words=["危险词"],
    )
    post = await service.run_post_call("模型输出包含危险词请过滤", redact_policy, SafetyContext())
    assert post.blocked is False
    assert post.text == "模型输出包含[CONTENT_REDACTED]请过滤"
    assert post.events[0].rule_type == "content_moderation_redacted"


@pytest.mark.asyncio
@respx.mock
async def test_saf04_http_moderation_hook_flagged_and_fail_open_vs_closed() -> None:
    """SAF-04: HttpModerationHook blocks flagged payloads and honors fail_open/fail_closed."""
    hook_url = "https://guardrail.example.com/moderate"
    async with httpx.AsyncClient() as client:
        # 1. Flagged by external hook
        respx.post(hook_url).mock(
            return_value=httpx.Response(
                200,
                json={"flagged": True, "categories": ["illegal"], "score": 0.96},
            )
        )
        checker = ContentModerationChecker(
            hook=HttpModerationHook(client, hook_url, fail_open=True)
        )
        policy = SafetyPolicy(content_moderation_action=ContentModerationAction.BLOCK)
        res = await checker.check_input("some text", policy, SafetyContext())
        assert res.blocked is True
        assert "illegal" in res.events[0].details["categories"]

        # 2. Timeout with fail_open=True allows request
        respx.post(hook_url).mock(side_effect=httpx.ReadTimeout("timeout"))
        res_open = await checker.check_input("some text", policy, SafetyContext())
        assert res_open.blocked is False

        # 3. Timeout with fail_open=False blocks request
        closed_checker = ContentModerationChecker(
            hook=HttpModerationHook(client, hook_url, fail_open=False)
        )
        res_closed = await closed_checker.check_input("some text", policy, SafetyContext())
        assert res_closed.blocked is True
        assert "hook_unavailable" in res_closed.events[0].details["categories"]
