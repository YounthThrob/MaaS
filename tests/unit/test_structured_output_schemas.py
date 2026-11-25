"""Unit tests for response_format request schemas (ADP-04)."""

from typing import Any

import pytest
from pydantic import ValidationError

from maas_gateway.modules.adapters.schemas import (
    ChatCompletionRequest,
    JsonObjectResponseFormat,
    JsonSchemaResponseFormat,
    TextResponseFormat,
)


def _base_payload(response_format: dict[str, Any]) -> dict[str, Any]:
    return {
        "model": "qwen2.5-72b",
        "messages": [{"role": "user", "content": "Extract person info"}],
        "response_format": response_format,
    }


def test_adp04_valid_response_format_types_accepted() -> None:
    """ADP-04: text, json_object, and json_schema response_format parse and dump cleanly."""
    req_text = ChatCompletionRequest.model_validate(_base_payload({"type": "text"}))
    assert isinstance(req_text.response_format, TextResponseFormat)
    assert req_text.model_dump(by_alias=True, exclude_none=True)["response_format"] == {
        "type": "text"
    }

    req_obj = ChatCompletionRequest.model_validate(_base_payload({"type": "json_object"}))
    assert isinstance(req_obj.response_format, JsonObjectResponseFormat)
    assert req_obj.model_dump(by_alias=True, exclude_none=True)["response_format"] == {
        "type": "json_object"
    }

    schema_body = {
        "type": "object",
        "properties": {"name": {"type": "string"}, "age": {"type": "integer"}},
        "required": ["name"],
    }
    req_schema = ChatCompletionRequest.model_validate(
        _base_payload(
            {
                "type": "json_schema",
                "json_schema": {
                    "name": "person_info",
                    "description": "Structured person extraction",
                    "schema": schema_body,
                    "strict": True,
                },
            }
        )
    )
    assert isinstance(req_schema.response_format, JsonSchemaResponseFormat)
    assert req_schema.response_format.json_schema.name == "person_info"
    assert req_schema.response_format.json_schema.schema_ == schema_body

    dumped = req_schema.model_dump(by_alias=True, exclude_none=True)
    assert dumped["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "person_info",
            "description": "Structured person extraction",
            "schema": schema_body,
            "strict": True,
        },
    }


@pytest.mark.parametrize(
    "bad_format",
    [
        {"type": "xml"},
        {"type": "json_schema"},
        {"type": "json_schema", "json_schema": {"name": "person"}},
        {"type": "json_schema", "json_schema": {"name": "", "schema": {"type": "object"}}},
        {"type": "json_schema", "json_schema": {"name": "person", "schema": "not-a-dict"}},
    ],
)
def test_adp04_invalid_response_format_returns_400(bad_format: dict[str, Any]) -> None:
    """ADP-04: malformed response_format raises Pydantic ValidationError (mapped to HTTP 400)."""
    with pytest.raises(ValidationError):
        ChatCompletionRequest.model_validate(_base_payload(bad_format))
