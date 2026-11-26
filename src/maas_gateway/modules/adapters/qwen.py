"""Qwen-specific adapter enforcing developer->system mapping and single leading system (ADP-01)."""

from maas_gateway.modules.adapters.openai_compat import OpenAICompatibleAdapter
from maas_gateway.modules.adapters.prompt import PromptNormalizer
from maas_gateway.modules.adapters.reasoning import ReasoningMode
from maas_gateway.modules.adapters.structured_output import StructuredOutputConfig
from maas_gateway.modules.adapters.tools import ToolCallAdapter


class QwenAdapter(OpenAICompatibleAdapter):
    """Protocol adapter tailored for Qwen models (vLLM/SGLang Hermes parser & Qwen API)."""

    def __init__(
        self,
        *,
        prompt_normalizer: PromptNormalizer | None = None,
        tool_adapter: ToolCallAdapter | None = None,
        structured_output_config: StructuredOutputConfig | None = None,
        reasoning_mode: ReasoningMode = "separate",
    ) -> None:
        super().__init__(
            prompt_normalizer=prompt_normalizer,
            tool_adapter=tool_adapter,
            structured_output_config=structured_output_config,
            reasoning_mode=reasoning_mode,
            map_developer_to_system=True,
            merge_system_messages=True,
        )
