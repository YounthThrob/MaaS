"""AdapterService registry selecting pluggable ChatAdapter implementations by provider & model."""

from collections.abc import Mapping
from typing import Literal

from maas_gateway.core.errors import UpstreamError
from maas_gateway.modules.adapters.base import ChatAdapter
from maas_gateway.modules.adapters.openai_compat import OpenAICompatibleAdapter
from maas_gateway.modules.adapters.prompt import PromptNormalizer
from maas_gateway.modules.adapters.qwen import QwenAdapter
from maas_gateway.modules.adapters.reasoning import ReasoningMode, ReasoningStreamParser
from maas_gateway.modules.adapters.structured_output import StructuredOutputConfig
from maas_gateway.modules.adapters.tools import ToolCallAdapter
from maas_gateway.modules.registry import ModelRecord, ProviderType


class AdapterService:
    """Public entrypoint for resolving model protocol adapters."""

    def __init__(
        self,
        *,
        scene_prompts: Mapping[str, str] | None = None,
        tool_call_fallback_mode: Literal["error", "prompt_json"] = "error",
        structured_output_config: StructuredOutputConfig | None = None,
        reasoning_mode: ReasoningMode = "separate",
    ) -> None:
        self._tool_call_fallback_mode: Literal["error", "prompt_json"] = tool_call_fallback_mode
        self._reasoning_mode: ReasoningMode = reasoning_mode
        prompt_normalizer = PromptNormalizer(scene_prompts)
        tool_adapter = ToolCallAdapter()
        so_config = structured_output_config or StructuredOutputConfig()

        openai_compat = OpenAICompatibleAdapter(
            prompt_normalizer=prompt_normalizer,
            tool_adapter=tool_adapter,
            structured_output_config=so_config,
            reasoning_mode=reasoning_mode,
        )
        self._qwen_adapter = QwenAdapter(
            prompt_normalizer=prompt_normalizer,
            tool_adapter=tool_adapter,
            structured_output_config=so_config,
            reasoning_mode=reasoning_mode,
        )
        self._adapters: dict[str, ChatAdapter] = {
            ProviderType.VLLM.value: openai_compat,
            ProviderType.SGLANG.value: openai_compat,
            ProviderType.OPENAI.value: openai_compat,
            ProviderType.DEEPSEEK.value: openai_compat,
            ProviderType.OPENAI_COMPATIBLE.value: openai_compat,
            ProviderType.QWEN.value: self._qwen_adapter,
        }

    @property
    def default_tool_fallback_mode(self) -> Literal["error", "prompt_json"]:
        """Return configured default fallback mode for tool_calling=false models."""
        return self._tool_call_fallback_mode

    def create_reasoning_stream_parser(self) -> ReasoningStreamParser:
        """Create a fresh per-stream ReasoningStreamParser for SSE normalization."""
        return ReasoningStreamParser(mode=self._reasoning_mode)

    def register(self, provider: str, adapter: ChatAdapter) -> None:
        """Register or override a ChatAdapter for a provider identifier."""
        self._adapters[provider] = adapter

    def get_adapter(self, provider: str) -> ChatAdapter:
        """Resolve adapter by provider identifier or raise 502 UpstreamError if unsupported."""
        adapter = self._adapters.get(provider)
        if adapter is None:
            raise UpstreamError(f"No adapter registered for provider '{provider}'")
        return adapter

    def resolve_adapter(self, model: ModelRecord) -> ChatAdapter:
        """Resolve adapter by model metadata, auto-selecting QwenAdapter for Qwen deployments."""
        if model.provider is ProviderType.QWEN:
            return self._qwen_adapter
        if model.provider in {ProviderType.VLLM, ProviderType.SGLANG} and (
            "qwen" in model.upstream_model.lower() or "qwen" in model.model_id.lower()
        ):
            return self._qwen_adapter
        return self.get_adapter(model.provider.value)
