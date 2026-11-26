"""Unit tests for Chinese PII detection, redaction, and streaming restoration (SAF-01, SAF-02)."""

import pytest

from maas_gateway.modules.adapters.schemas import ChatMessage
from maas_gateway.modules.safety import (
    PiiAction,
    PiiType,
    SafetyPolicy,
    SafetyService,
    StreamPiiRestorer,
)


@pytest.mark.asyncio
async def test_saf02_pii_mask_all_five_chinese_entity_types() -> None:
    """SAF-02: mask action redacts phone, ID card, Luhn bank card, email, and IPv4."""
    service = SafetyService()
    policy = SafetyPolicy(pii_action=PiiAction.MASK)
    # Synthetic fake test values (never real PII); 4111111111111111 is a standard Luhn test card
    text = (
        "手机 13812345678 身份证 110101199001011234 "
        "银行卡 4111111111111111 邮箱 alice@example.com IP 192.168.10.25"
    )
    res = await service.run_pre_call([ChatMessage(role="user", content=text)], policy)

    assert not res.blocked
    masked = str(res.messages[0].content)
    assert "138****5678" in masked
    assert "110***********1234" in masked
    assert "************1111" in masked
    assert "a***@example.com" in masked
    assert "192.168.*.*" in masked
    # No plaintext values leaked in masked text or safety event details
    for secret in ("13812345678", "110101199001011234", "4111111111111111", "alice@example.com"):
        assert secret not in masked
        assert secret not in str(res.events)
    assert len(res.events) == 1
    assert res.events[0].rule_type == "pii_mask"
    assert res.events[0].details["entities"] == {
        "email": 1,
        "id_card": 1,
        "bank_card": 1,
        "phone": 1,
        "ipv4": 1,
    }


@pytest.mark.asyncio
async def test_saf02_pii_pseudonymize_and_restore_roundtrip() -> None:
    """SAF-02: pseudonymize replaces PII with stable placeholders and restores on Post-call."""
    service = SafetyService()
    policy = SafetyPolicy(pii_action=PiiAction.PSEUDONYMIZE, pii_types=[PiiType.PHONE])
    msg = ChatMessage(
        role="user",
        content="请给 13812345678 发短信，再确认一遍 13812345678 和 13900001111",
    )
    pre = await service.run_pre_call([msg], policy)

    assert not pre.blocked
    assert pre.messages[0].content == (
        "请给 [PII_PHONE_1] 发短信，再确认一遍 [PII_PHONE_1] 和 [PII_PHONE_2]"
    )
    assert pre.context.pii_map == {
        "[PII_PHONE_1]": "13812345678",
        "[PII_PHONE_2]": "13900001111",
    }

    post = await service.run_post_call(
        "已通知 [PII_PHONE_1] 与 [PII_PHONE_2]。",
        policy,
        pre.context,
    )
    assert post.text == "已通知 13812345678 与 13900001111。"


@pytest.mark.asyncio
async def test_saf02_pii_block_short_circuits_pre_call() -> None:
    """SAF-02: block action stops request and emits pii_blocked event without plaintext."""
    service = SafetyService()
    policy = SafetyPolicy(pii_action=PiiAction.BLOCK, pii_types=[PiiType.PHONE, PiiType.ID_CARD])
    pre = await service.run_pre_call(
        [ChatMessage(role="user", content="我的手机号是 13812345678")],
        policy,
    )

    assert pre.blocked is True
    assert pre.block_reason is not None
    assert len(pre.events) == 1
    assert pre.events[0].rule_type == "pii_blocked"
    assert pre.events[0].action == "block"
    assert "13812345678" not in str(pre.events[0].model_dump())


def test_saf02_stream_pii_restorer_handles_split_placeholder_chunks() -> None:
    """SAF-02: StreamPiiRestorer restores placeholders split arbitrarily across SSE chunks."""
    restorer = StreamPiiRestorer({"[PII_PHONE_1]": "13812345678"})
    pieces = ["已发给 ", "[PII_", "PHONE", "_1]", "，请查收", "[普通文本"]
    emitted = "".join(restorer.feed(p) for p in pieces) + restorer.flush()
    assert emitted == "已发给 13812345678，请查收[普通文本"


@pytest.mark.asyncio
async def test_saf02_multimodal_content_list_redaction_and_block() -> None:
    """SAF-02: SafetyService inspects text parts inside multimodal content arrays."""
    service = SafetyService()
    msg = ChatMessage(
        role="user",
        content=[
            {"type": "text", "text": "联系邮箱 bob@example.com"},
            {"type": "image_url", "image_url": {"url": "https://example.com/img.png"}},
        ],
    )
    res = await service.run_pre_call([msg], SafetyPolicy(pii_action=PiiAction.MASK))
    assert not res.blocked
    assert isinstance(res.messages[0].content, list)
    assert res.messages[0].content[0]["text"] == "联系邮箱 b***@example.com"

    blocked = await service.run_pre_call([msg], SafetyPolicy(pii_action=PiiAction.BLOCK))
    assert blocked.blocked is True
