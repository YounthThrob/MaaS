"""Structured output capability checks, payload adaptation, and JSON validation (ADP-04)."""

import json
from dataclasses import dataclass
from typing import Any, Literal, NoReturn

from maas_gateway.core.errors import InvalidStructuredOutputError, ResponseFormatNotSupportedError
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.adapters.schemas import (
    ChatCompletionResponse,
    JsonObjectResponseFormat,
    JsonSchemaResponseFormat,
    ResponseFormat,
    TextResponseFormat,
)
from maas_gateway.modules.registry import ModelRecord, ProviderType

_logger = get_logger("maas_gateway.adapters.structured_output")


@dataclass(frozen=True)
class StructuredOutputConfig:
    """Runtime configuration for structured output adaptation and validation."""

    validate_output: bool = False
    vllm_guided_decoding_mode: Literal["response_format", "guided_json"] = "response_format"


def validate_model_supports_response_format(
    response_format: ResponseFormat | None,
    model: ModelRecord,
) -> None:
    """Verify the target model supports structured JSON output when requested."""
    if response_format is None or isinstance(response_format, TextResponseFormat):
        return
    if (
        isinstance(response_format, (JsonObjectResponseFormat, JsonSchemaResponseFormat))
        and not model.capabilities.json_schema
    ):
        raise ResponseFormatNotSupportedError(
            f"Model '{model.model_id}' does not support structured output response_format",
            param="response_format",
        )


def adapt_response_format_payload(
    body: dict[str, Any],  # Any: upstream JSON request payload
    response_format: ResponseFormat | None,
    *,
    provider: ProviderType,
    vllm_mode: Literal["response_format", "guided_json"] = "response_format",
) -> dict[str, Any]:  # Any: upstream JSON request payload
    """Adapt response_format into the target provider's guided decoding payload."""
    if response_format is None:
        return body

    if (
        provider is ProviderType.VLLM
        and vllm_mode == "guided_json"
        and isinstance(response_format, JsonSchemaResponseFormat)
    ):
        body.pop("response_format", None)
        body["guided_json"] = response_format.json_schema.schema_
        return body

    body["response_format"] = response_format.model_dump(by_alias=True, exclude_none=True)
    return body


def _fail_invalid_output(
    *,
    model_id: str,
    response_format_type: str,
    reason: str,
) -> NoReturn:
    """Log metadata-only warning (never content plaintext) and raise 502 error."""
    _logger.warning(
        "invalid_structured_output",
        model_id=model_id,
        response_format_type=response_format_type,
        reason=reason,
    )
    raise InvalidStructuredOutputError("Upstream returned invalid structured JSON output")


def validate_structured_output_response(
    response: ChatCompletionResponse,
    response_format: ResponseFormat | None,
    *,
    model_id: str,
) -> None:
    """Validate non-streaming completion text choices against JSON structured output rules."""
    if not isinstance(response_format, (JsonObjectResponseFormat, JsonSchemaResponseFormat)):
        return

    require_object = isinstance(response_format, JsonObjectResponseFormat) or (
        isinstance(response_format, JsonSchemaResponseFormat)
        and response_format.json_schema.schema_.get("type") == "object"
    )

    for choice in response.choices:
        if choice.finish_reason == "tool_calls" or choice.message.tool_calls:
            continue
        if choice.message.refusal:
            continue

        content = choice.message.content
        if not isinstance(content, str) or not content.strip():
            _fail_invalid_output(
                model_id=model_id,
                response_format_type=response_format.type,
                reason="empty_or_non_string_content",
            )

        try:
            parsed = json.loads(content)
        except ValueError:
            _fail_invalid_output(
                model_id=model_id,
                response_format_type=response_format.type,
                reason="json_decode_error",
            )

        if require_object and not isinstance(parsed, dict):
            _fail_invalid_output(
                model_id=model_id,
                response_format_type=response_format.type,
                reason="root_not_object",
            )
