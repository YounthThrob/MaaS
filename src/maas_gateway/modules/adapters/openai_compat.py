"""OpenAI-compatible adapter for vLLM, SGLang, OpenAI, DeepSeek, and compatible upstreams."""

import json
from typing import Any

from pydantic import ValidationError

from maas_gateway.core.errors import UpstreamError
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.adapters.prompt import PromptNormalizer
from maas_gateway.modules.adapters.reasoning import (
    ReasoningMode,
    ReasoningStreamParser,
    normalize_reasoning_message,
)
from maas_gateway.modules.adapters.schemas import (
    AdapterContext,
    ChatCompletionRequest,
    ChatCompletionResponse,
    NormalizedStreamChunk,
    UpstreamRequest,
    UsageInfo,
)
from maas_gateway.modules.adapters.streaming import encode_sse_data
from maas_gateway.modules.adapters.structured_output import (
    StructuredOutputConfig,
    adapt_response_format_payload,
    validate_model_supports_response_format,
    validate_structured_output_response,
)
from maas_gateway.modules.adapters.tools import ToolCallAdapter
from maas_gateway.modules.registry import ModelRecord, ProviderType

_logger = get_logger("maas_gateway.adapters.openai_compat")


class OpenAICompatibleAdapter:
    """Stateless adapter for OpenAI-compatible /v1/chat/completions endpoints."""

    def __init__(
        self,
        *,
        prompt_normalizer: PromptNormalizer | None = None,
        tool_adapter: ToolCallAdapter | None = None,
        structured_output_config: StructuredOutputConfig | None = None,
        reasoning_mode: ReasoningMode = "separate",
        map_developer_to_system: bool | None = None,
        merge_system_messages: bool = False,
    ) -> None:
        self._prompt_normalizer = prompt_normalizer or PromptNormalizer()
        self._tool_adapter = tool_adapter or ToolCallAdapter()
        self._structured_output_config = structured_output_config or StructuredOutputConfig()
        self._reasoning_mode: ReasoningMode = reasoning_mode
        self._map_developer_to_system = map_developer_to_system
        self._merge_system_messages = merge_system_messages

    def _should_map_developer(self, model: ModelRecord) -> bool:
        if self._map_developer_to_system is not None:
            return self._map_developer_to_system
        return model.provider is not ProviderType.OPENAI

    def build_request(
        self,
        request: ChatCompletionRequest,
        model: ModelRecord,
        api_key: str | None,
        *,
        context: AdapterContext | None = None,
    ) -> UpstreamRequest:
        """Build upstream POST /v1/chat/completions payload with Prompt & Tool adaptation."""
        base = model.api_base.rstrip("/")
        url = f"{base}/chat/completions" if base.endswith("/v1") else f"{base}/v1/chat/completions"

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        validate_model_supports_response_format(request.response_format, model)

        fallback_mode = context.tool_fallback_mode if context is not None else "error"
        tool_prep = self._tool_adapter.prepare_request(
            request,
            model,
            fallback_mode=fallback_mode,
        )
        if context is not None and tool_prep.fallback_active:
            context.tool_fallback_active = True

        normalized_messages = self._prompt_normalizer.normalize_messages(
            request.messages,
            map_developer_to_system=self._should_map_developer(model),
            merge_system_messages=self._merge_system_messages,
            scene=context.scene if context is not None else None,
            extra_system_suffix=tool_prep.fallback_prompt,
        )

        body = request.model_dump(by_alias=True, exclude_none=True)
        body["model"] = model.upstream_model
        body["messages"] = normalized_messages
        body["stream"] = request.stream
        adapt_response_format_payload(
            body,
            request.response_format,
            provider=model.provider,
            vllm_mode=self._structured_output_config.vllm_guided_decoding_mode,
        )
        if not tool_prep.include_native_tools:
            body.pop("tools", None)
            body.pop("tool_choice", None)
        if request.stream:
            stream_options = dict(request.stream_options) if request.stream_options else {}
            stream_options["include_usage"] = True
            body["stream_options"] = stream_options

        return UpstreamRequest(url=url, headers=headers, json_body=body)

    def parse_response(
        self,
        raw_body: dict[str, Any],  # Any: raw JSON object from upstream
        model: ModelRecord,
        *,
        context: AdapterContext | None = None,
        request: ChatCompletionRequest | None = None,
    ) -> ChatCompletionResponse:
        """Validate upstream response, normalize tool_calls, and rewrite model to model_id."""
        fallback_active = context.tool_fallback_active if context is not None else False
        normalized = self._tool_adapter.normalize_response(
            raw_body,
            fallback_active=fallback_active,
        )
        choices = normalized.get("choices")
        if isinstance(choices, list) and self._reasoning_mode != "passthrough":
            for choice in choices:
                if isinstance(choice, dict) and isinstance(choice.get("message"), dict):
                    choice["message"] = normalize_reasoning_message(
                        choice["message"],
                        mode=self._reasoning_mode,
                    )
        normalized["model"] = model.model_id
        try:
            response = ChatCompletionResponse.model_validate(normalized)
        except ValidationError as exc:
            raise UpstreamError("Invalid response payload from upstream") from exc

        if (
            self._structured_output_config.validate_output
            and request is not None
            and request.response_format is not None
        ):
            validate_structured_output_response(
                response,
                request.response_format,
                model_id=model.model_id,
            )
        return response

    def normalize_stream_chunk(
        self,
        raw_data: str,
        model: ModelRecord,
        *,
        reasoning_parser: ReasoningStreamParser | None = None,
    ) -> NormalizedStreamChunk:
        """Normalize an SSE data payload: rewrite model_id, reasoning tags, usage & delta chars."""
        stripped = raw_data.strip()
        if stripped == "[DONE]":
            return NormalizedStreamChunk(
                sse_frame=encode_sse_data("[DONE]"),
                is_done=True,
            )

        try:
            payload = json.loads(stripped)
        except ValueError:
            _logger.warning("upstream_non_json_sse_chunk", model_id=model.model_id)
            return NormalizedStreamChunk(sse_frame=encode_sse_data(raw_data))

        if not isinstance(payload, dict):
            return NormalizedStreamChunk(sse_frame=encode_sse_data(raw_data))

        payload["model"] = model.model_id

        usage: UsageInfo | None = None
        raw_usage = payload.get("usage")
        if isinstance(raw_usage, dict):
            try:
                usage = UsageInfo.model_validate(raw_usage)
            except ValidationError:
                usage = None

        delta_chars = 0
        choices = payload.get("choices")
        if isinstance(choices, list):
            for choice in choices:
                if not isinstance(choice, dict):
                    continue
                delta = choice.get("delta")
                if not isinstance(delta, dict):
                    continue
                if reasoning_parser is not None and reasoning_parser.mode != "passthrough":
                    raw_c = delta.get("content") if isinstance(delta.get("content"), str) else None
                    raw_r = (
                        delta.get("reasoning_content")
                        if isinstance(delta.get("reasoning_content"), str)
                        else None
                    )
                    if raw_c is not None or raw_r is not None:
                        norm_c, norm_r = reasoning_parser.feed(raw_c, raw_r)
                        if norm_c is not None:
                            delta["content"] = norm_c
                        else:
                            delta.pop("content", None)
                        if norm_r is not None:
                            delta["reasoning_content"] = norm_r
                        else:
                            delta.pop("reasoning_content", None)
                content = delta.get("content")
                if isinstance(content, str):
                    delta_chars += len(content)
                reasoning = delta.get("reasoning_content")
                if isinstance(reasoning, str):
                    delta_chars += len(reasoning)

        serialized = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
        return NormalizedStreamChunk(
            sse_frame=encode_sse_data(serialized),
            usage=usage,
            delta_chars=delta_chars,
        )
