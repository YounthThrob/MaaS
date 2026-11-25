"""Tool Calling capability validation, response normalization, and Prompt JSON fallback (ADP-03)."""

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

from maas_gateway.core.errors import ToolsNotSupportedError, UpstreamError
from maas_gateway.modules.adapters.schemas import (
    ChatCompletionRequest,
    ToolDefinition,
)
from maas_gateway.modules.registry import ModelRecord

_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


@dataclass(frozen=True)
class ToolPreparationResult:
    """Result of preparing a request's tools/tool_choice for an upstream model."""

    include_native_tools: bool
    fallback_prompt: str | None = None
    fallback_active: bool = False


def _build_prompt_json_instruction(tools: Sequence[ToolDefinition]) -> str:
    tools_spec = [t.model_dump(exclude_none=True) for t in tools]
    serialized = json.dumps(tools_spec, ensure_ascii=False, separators=(",", ":"))
    return (
        "You have access to the following tools:\n"
        f"{serialized}\n"
        "If you need to call one or more tools, respond ONLY with a JSON object in the exact "
        'format: {"tool_calls":[{"name":"<tool_name>","arguments":{...}}]}. '
        "Otherwise, reply normally in plain text."
    )


def _normalize_single_tool_call(raw_call: Any) -> dict[str, Any]:  # Any: raw upstream dict
    if not isinstance(raw_call, dict):
        raise UpstreamError("Upstream returned malformed tool_calls entry")

    raw_type = raw_call.get("type")
    if raw_type is None or raw_type == "function":
        call_type = "function"
    else:
        raise UpstreamError(f"Upstream returned unsupported tool call type '{raw_type}'")

    raw_id = raw_call.get("id")
    call_id = (
        raw_id.strip() if isinstance(raw_id, str) and raw_id.strip() else f"call_{uuid4().hex[:24]}"
    )

    raw_fn = raw_call.get("function")
    if not isinstance(raw_fn, dict):
        raise UpstreamError("Upstream tool call is missing function payload")

    fn_name = raw_fn.get("name")
    if not isinstance(fn_name, str) or not fn_name.strip():
        raise UpstreamError("Upstream tool call is missing function name")

    raw_args = raw_fn.get("arguments")
    if raw_args is None or raw_args == "":
        normalized_args = "{}"
    elif isinstance(raw_args, dict):
        normalized_args = json.dumps(raw_args, ensure_ascii=False, separators=(",", ":"))
    elif isinstance(raw_args, str):
        try:
            json.loads(raw_args)
        except ValueError as exc:
            raise UpstreamError("Upstream tool call arguments is not valid JSON") from exc
        normalized_args = raw_args
    else:
        raise UpstreamError("Upstream tool call arguments has invalid type")

    return {
        "id": call_id,
        "type": call_type,
        "function": {
            "name": fn_name.strip(),
            "arguments": normalized_args,
        },
    }


def _try_extract_fallback_tool_calls(content: str) -> list[dict[str, Any]] | None:
    stripped = content.strip()
    if not stripped:
        return None

    candidates = [stripped]
    fence_match = _CODE_FENCE_RE.search(stripped)
    if fence_match:
        candidates.insert(0, fence_match.group(1).strip())

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except ValueError:
            continue
        if not isinstance(parsed, dict):
            continue
        raw_calls = parsed.get("tool_calls")
        if not isinstance(raw_calls, list) or not raw_calls:
            continue

        extracted: list[dict[str, Any]] = []
        valid = True
        for item in raw_calls:
            if not isinstance(item, dict):
                valid = False
                break
            name = item.get("name")
            args = item.get("arguments", {})
            if not isinstance(name, str) or not name.strip() or not isinstance(args, dict):
                valid = False
                break
            extracted.append(
                {
                    "id": f"call_{uuid4().hex[:24]}",
                    "type": "function",
                    "function": {
                        "name": name.strip(),
                        "arguments": json.dumps(args, ensure_ascii=False, separators=(",", ":")),
                    },
                }
            )
        if valid and extracted:
            return extracted
    return None


class ToolCallAdapter:
    """Validates tool capabilities, normalizes upstream tool_calls, and handles JSON fallback."""

    def prepare_request(
        self,
        request: ChatCompletionRequest,
        model: ModelRecord,
        *,
        fallback_mode: Literal["error", "prompt_json"] = "error",
    ) -> ToolPreparationResult:
        """Check model.capabilities.tool_calling and decide native passthrough vs fallback."""
        has_tools = bool(request.tools) or request.tool_choice is not None
        if not has_tools:
            return ToolPreparationResult(include_native_tools=False)

        if model.capabilities.tool_calling:
            return ToolPreparationResult(include_native_tools=True)

        if fallback_mode == "prompt_json" and request.tools:
            return ToolPreparationResult(
                include_native_tools=False,
                fallback_prompt=_build_prompt_json_instruction(request.tools),
                fallback_active=True,
            )

        raise ToolsNotSupportedError(
            f"Model '{model.model_id}' does not support tool_calling",
            param="tools",
        )

    def normalize_response(
        self,
        raw_body: dict[str, Any],  # Any: raw upstream JSON dict
        *,
        fallback_active: bool = False,
    ) -> dict[str, Any]:
        """Validate/normalize native tool_calls or extract Prompt JSON fallback tool_calls."""
        choices = raw_body.get("choices")
        if not isinstance(choices, list):
            return raw_body

        normalized_choices: list[Any] = []
        for choice in choices:
            if not isinstance(choice, dict):
                normalized_choices.append(choice)
                continue
            choice_copy = dict(choice)
            message = choice_copy.get("message")
            if isinstance(message, dict):
                msg_copy = dict(message)
                raw_tool_calls = msg_copy.get("tool_calls")
                if raw_tool_calls is not None:
                    if not isinstance(raw_tool_calls, list):
                        raise UpstreamError("Upstream returned non-list tool_calls field")
                    if raw_tool_calls:
                        msg_copy["tool_calls"] = [
                            _normalize_single_tool_call(tc) for tc in raw_tool_calls
                        ]
                        choice_copy["finish_reason"] = "tool_calls"
                elif fallback_active and isinstance(msg_copy.get("content"), str):
                    extracted = _try_extract_fallback_tool_calls(msg_copy["content"])
                    if extracted is not None:
                        msg_copy["tool_calls"] = extracted
                        msg_copy["content"] = None
                        choice_copy["finish_reason"] = "tool_calls"
                choice_copy["message"] = msg_copy
            normalized_choices.append(choice_copy)

        result = dict(raw_body)
        result["choices"] = normalized_choices
        return result
