"""OpenAI-compatible chat completion DTOs and upstream request contract (ADP-01~04)."""

from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class TextResponseFormat(BaseModel):
    """OpenAI plain text response_format."""

    model_config = ConfigDict(extra="allow")

    type: Literal["text"]


class JsonObjectResponseFormat(BaseModel):
    """OpenAI JSON object response_format."""

    model_config = ConfigDict(extra="allow")

    type: Literal["json_object"]


class JsonSchemaSpec(BaseModel):
    """OpenAI json_schema specification inside response_format."""

    model_config = ConfigDict(populate_by_name=True, extra="allow")

    name: str = Field(min_length=1)
    schema_: dict[str, Any] = Field(alias="schema")  # Any: arbitrary JSON Schema object
    description: str | None = None
    strict: bool | None = None


class JsonSchemaResponseFormat(BaseModel):
    """OpenAI structured JSON Schema response_format."""

    model_config = ConfigDict(extra="allow")

    type: Literal["json_schema"]
    json_schema: JsonSchemaSpec


ResponseFormat = Annotated[
    TextResponseFormat | JsonObjectResponseFormat | JsonSchemaResponseFormat,
    Field(discriminator="type"),
]


class FunctionDefinition(BaseModel):
    """OpenAI function tool definition."""

    model_config = ConfigDict(extra="allow")

    name: str = Field(min_length=1)
    description: str | None = None
    parameters: dict[str, Any] | None = None  # Any: arbitrary JSON Schema


class ToolDefinition(BaseModel):
    """OpenAI tool definition (currently type='function')."""

    model_config = ConfigDict(extra="allow")

    type: Literal["function"]
    function: FunctionDefinition


class FunctionCall(BaseModel):
    """OpenAI assistant function call entry."""

    model_config = ConfigDict(extra="allow")

    name: str = Field(min_length=1)
    arguments: str


class ToolCall(BaseModel):
    """OpenAI assistant tool_calls entry."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1)
    type: Literal["function"] = "function"
    function: FunctionCall


@dataclass
class AdapterContext:
    """Per-request adapter execution context (scene, tool fallback state)."""

    scene: str | None = None
    tool_fallback_mode: Literal["error", "prompt_json"] = "error"
    tool_fallback_active: bool = False


class ChatMessage(BaseModel):
    """Single chat message allowing standard OpenAI optional fields (name, tool_calls, etc.)."""

    model_config = ConfigDict(extra="allow")

    role: str = Field(min_length=1)
    content: str | list[dict[str, Any]] | None = None  # Any: multimodal content parts
    tool_calls: list[ToolCall] | None = None
    refusal: str | None = None


class ChatCompletionRequest(BaseModel):
    """OpenAI-compatible /v1/chat/completions request allowing forward-compatible parameters."""

    model_config = ConfigDict(extra="allow")

    model: str = Field(min_length=1)
    messages: list[ChatMessage] = Field(min_length=1)
    stream: bool = False
    stream_options: dict[str, Any] | None = None  # Any: OpenAI stream_options mapping
    tools: list[ToolDefinition] | None = None
    tool_choice: str | dict[str, Any] | None = None  # Any: OpenAI tool_choice union
    response_format: ResponseFormat | None = None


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
