"""OpenAI-compatible chat completion DTOs and upstream request contract (ADP-01)."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ChatMessage(BaseModel):
    """Single chat message allowing standard OpenAI optional fields (name, tool_calls, etc.)."""

    model_config = ConfigDict(extra="allow")

    role: str = Field(min_length=1)
    content: str | list[dict[str, Any]] | None = None  # Any: multimodal content parts


class ChatCompletionRequest(BaseModel):
    """OpenAI-compatible /v1/chat/completions request allowing forward-compatible parameters."""

    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1)
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    stream_options: dict[str, Any] | None = None  # Any: OpenAI stream_options mapping


class ChatChoice(BaseModel):
    """Single completion choice."""

    model_config = ConfigDict(extra="allow")

    index: int
    message: ChatMessage
    finish_reason: str | None = None


class UsageInfo(BaseModel):
    """Token usage summary returned by upstream."""

    model_config = ConfigDict(extra="allow")

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatCompletionResponse(BaseModel):
    """OpenAI-compatible non-streaming chat completion response."""

    model_config = ConfigDict(extra="allow")

    id: str
    object: str = "chat.completion"
    created: int
    model: str
    choices: list[ChatChoice]
    usage: UsageInfo | None = None


class UpstreamRequest(BaseModel):
    """Prepared HTTP request sent to an upstream inference engine."""

    model_config = ConfigDict(frozen=True)

    method: str = "POST"
    url: str
    headers: dict[str, str]
    json_body: dict[str, Any]  # Any: arbitrary JSON-serializable OpenAI parameters


class StreamUsageSummary(BaseModel):
    """Token usage summary emitted at the end of a streaming completion."""

    model_config = ConfigDict(frozen=True)

    prompt_tokens: int = Field(ge=0)
    completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    is_estimated: bool = False


class NormalizedStreamChunk(BaseModel):
    """Single normalized SSE event ready for zero-buffer downstream emission."""

    model_config = ConfigDict(frozen=True)

    sse_frame: str
    usage: UsageInfo | None = None
    delta_chars: int = Field(default=0, ge=0)
    is_done: bool = False
