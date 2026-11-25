"""Unit tests for PromptNormalizer (ADP-02)."""

from maas_gateway.modules.adapters.prompt import PromptNormalizer
from maas_gateway.modules.adapters.schemas import ChatMessage


def test_adp02_merge_multiple_system_and_developer_messages() -> None:
    """ADP-02: Merge system and developer messages in order into one leading system message."""
    normalizer = PromptNormalizer()
    messages = [
        ChatMessage(role="system", content="S1"),
        ChatMessage(role="developer", content="D1"),
        ChatMessage(role="user", content="U1"),
        ChatMessage(role="system", content=[{"type": "text", "text": "S2"}]),
    ]
    out = normalizer.normalize_messages(
        messages,
        map_developer_to_system=True,
        merge_system_messages=True,
    )
    assert out == [
        {"role": "system", "content": "S1\n\nD1\n\nS2"},
        {"role": "user", "content": "U1"},
    ]


def test_adp02_user_only_messages_no_empty_system_inserted() -> None:
    """ADP-02: User/assistant-only conversation does not get an empty system message inserted."""
    normalizer = PromptNormalizer()
    messages = [
        ChatMessage(role="user", content="Hello"),
        ChatMessage(role="assistant", content="Hi"),
    ]
    out = normalizer.normalize_messages(
        messages,
        map_developer_to_system=True,
        merge_system_messages=True,
    )
    assert out == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi"},
    ]


def test_adp02_inject_scene_system_prompt_prefix() -> None:
    """ADP-02: Configured X-Maas-Scene template is prepended ahead of existing system/developer."""
    normalizer = PromptNormalizer({"coding": "You are a precise coding assistant."})
    messages = [
        ChatMessage(role="developer", content="Use Python 3.10+"),
        ChatMessage(role="user", content="Write a parser"),
    ]
    out = normalizer.normalize_messages(
        messages,
        map_developer_to_system=True,
        merge_system_messages=True,
        scene="coding",
    )
    assert out == [
        {
            "role": "system",
            "content": "You are a precise coding assistant.\n\nUse Python 3.10+",
        },
        {"role": "user", "content": "Write a parser"},
    ]


def test_adp02_unconfigured_scene_keeps_messages_unchanged() -> None:
    """ADP-02: Unconfigured scene name injects nothing and preserves original messages."""
    normalizer = PromptNormalizer({"coding": "Code prompt"})
    messages = [ChatMessage(role="user", content="Hello")]
    out = normalizer.normalize_messages(
        messages,
        map_developer_to_system=True,
        merge_system_messages=True,
        scene="chat",
    )
    assert out == [{"role": "user", "content": "Hello"}]
