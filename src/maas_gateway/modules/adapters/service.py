"""AdapterService registry selecting pluggable ChatAdapter implementations by provider."""

from maas_gateway.core.errors import UpstreamError
from maas_gateway.modules.adapters.base import ChatAdapter
from maas_gateway.modules.adapters.openai_compat import OpenAICompatibleAdapter
from maas_gateway.modules.registry import ProviderType


class AdapterService:
    """Public entrypoint for resolving model protocol adapters."""

    def __init__(self) -> None:
        openai_compat = OpenAICompatibleAdapter()
        self._adapters: dict[str, ChatAdapter] = {
            ProviderType.VLLM.value: openai_compat,
            ProviderType.SGLANG.value: openai_compat,
            ProviderType.OPENAI.value: openai_compat,
            ProviderType.DEEPSEEK.value: openai_compat,
            ProviderType.OPENAI_COMPATIBLE.value: openai_compat,
        }

    def register(self, provider: str, adapter: ChatAdapter) -> None:
        """Register or override a ChatAdapter for a provider identifier."""
        self._adapters[provider] = adapter

    def get_adapter(self, provider: str) -> ChatAdapter:
        """Resolve adapter for a provider or raise 502 UpstreamError if unsupported."""
        adapter = self._adapters.get(provider)
        if adapter is None:
            raise UpstreamError(f"No adapter registered for provider '{provider}'")
        return adapter
