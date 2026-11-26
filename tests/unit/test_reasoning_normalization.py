"""Unit tests for reasoning <think> & reasoning_content normalization (ADP-05)."""

from maas_gateway.modules.adapters.reasoning import (
    ReasoningStreamParser,
    normalize_reasoning_message,
)


def test_adp05_separate_mode_extracts_think_tags() -> None:
    """ADP-05: separate mode extracts <think>...</think> into reasoning_content."""
    msg = {"role": "assistant", "content": "<think>step 1\nstep 2</think>\nFinal answer"}
    out = normalize_reasoning_message(msg, mode="separate")
    assert out["content"] == "Final answer"
    assert out["reasoning_content"] == "step 1\nstep 2"


def test_adp05_strip_mode_removes_think_and_reasoning_field() -> None:
    """ADP-05: strip mode removes <think> blocks and drops reasoning_content."""
    msg = {
        "role": "assistant",
        "content": "<think>internal plan</think>Clean answer",
        "reasoning_content": "extra thoughts",
    }
    out = normalize_reasoning_message(msg, mode="strip")
    assert out["content"] == "Clean answer"
    assert "reasoning_content" not in out


def test_adp05_passthrough_preserves_raw_output() -> None:
    """ADP-05: passthrough mode returns original message unmodified."""
    msg = {
        "role": "assistant",
        "content": "<think>raw</think>Answer",
        "reasoning_content": "meta",
    }
    out = normalize_reasoning_message(msg, mode="passthrough")
    assert out == msg


def test_adp05_stream_parser_handles_split_think_tags() -> None:
    """ADP-05: ReasoningStreamParser cleanly splits <think>/< /think> across chunk boundaries."""
    parser = ReasoningStreamParser(mode="separate")
    chunks = ["<thi", "nk>plan", " step</th", "ink>Hello", " world"]
    content_acc: list[str] = []
    reasoning_acc: list[str] = []

    for part in chunks:
        c, r = parser.feed(part, None)
        if c:
            content_acc.append(c)
        if r:
            reasoning_acc.append(r)
    c_tail, r_tail = parser.flush()
    if c_tail:
        content_acc.append(c_tail)
    if r_tail:
        reasoning_acc.append(r_tail)

    assert "".join(reasoning_acc) == "plan step"
    assert "".join(content_acc) == "Hello world"

    # Strip mode drops all reasoning output while keeping clean content
    strip_parser = ReasoningStreamParser(mode="strip")
    strip_content: list[str] = []
    for part in chunks:
        c, r = strip_parser.feed(part, "upstream_reasoning")
        assert r is None
        if c:
            strip_content.append(c)
    assert "".join(strip_content) == "Hello world"
