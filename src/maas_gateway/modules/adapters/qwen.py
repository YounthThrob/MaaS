"""Qwen-specific adapter enforcing developer->system mapping and single leading system (ADP-01)."""

from maas_gateway.modules.adapters.openai_compat import OpenAICompatibleAdapter
from maas_gateway.modules.adapters.prompt import PromptNormalizer
from maas_gateway.modules.adapters.tools import ToolCallAdapter


class QwenAdapter(OpenAICompatibleAdapter):
    """Protocol adapter tailored for Qwen models (vLLM/SGLang Hermes parser & Qwen API)."""

    def __init__(
        self,
        *,
        prompt_normalizer: PromptNormalizer | None = None,
        tool_adapter: ToolCallAdapter | None = None,
    ) -> None:
        super().__init__(
            prompt_normalizer=prompt_normalizer,
            tool_adapter=tool_adapter,
            map_developer_to_system=True,
            merge_system_messages=True,
        )
