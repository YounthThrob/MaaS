"""Stateless PromptNormalizer for developer->system mapping, merging, and scene prompts (ADP-02)."""

from collections.abc import Mapping, Sequence
from typing import Any

from maas_gateway.modules.adapters.schemas import ChatMessage


def _extract_text_content(content: str | list[dict[str, Any]] | None) -> str:  # Any: content parts
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
        return "\n".join(parts)
    return ""


class PromptNormalizer:
    """Normalizes OpenAI message sequences according to target model prompt capabilities."""

    def __init__(self, scene_prompts: Mapping[str, str] | None = None) -> None:
        self._scene_prompts: dict[str, str] = {
            k.strip().lower(): v.strip()
            for k, v in (scene_prompts or {}).items()
            if k.strip() and v.strip()
        }

    def get_scene_prompt(self, scene: str | None) -> str | None:
        """Lookup configured system prompt template for X-Maas-Scene."""
        if not scene:
            return None
        return self._scene_prompts.get(scene.strip().lower())

    def normalize_messages(
        self,
        messages: Sequence[ChatMessage],
        *,
        map_developer_to_system: bool,
        merge_system_messages: bool,
        scene: str | None = None,
        extra_system_suffix: str | None = None,
    ) -> list[dict[str, Any]]:  # Any: serialized OpenAI message dicts
        """Normalize roles, merge system prompts, and inject optional scene/tool instructions."""
        scene_prompt = self.get_scene_prompt(scene)
        suffix = extra_system_suffix.strip() if extra_system_suffix else None

        # Fast path when no transformation is needed
        if (
            not map_developer_to_system
            and not merge_system_messages
            and scene_prompt is None
            and suffix is None
        ):
            return [m.model_dump(exclude_none=True) for m in messages]

        system_segments: list[str] = []
        if scene_prompt:
            system_segments.append(scene_prompt)

        other_messages: list[dict[str, Any]] = []
        for msg in messages:
            dumped = msg.model_dump(exclude_none=True)
            role = dumped["role"]
            if role == "developer" and map_developer_to_system:
                role = "system"
                dumped["role"] = "system"

            if role == "system" and merge_system_messages:
                text = _extract_text_content(msg.content)
                if text:
                    system_segments.append(text)
            else:
                other_messages.append(dumped)

        if suffix:
            system_segments.append(suffix)

        if merge_system_messages:
            if system_segments:
                merged_sys: dict[str, Any] = {
                    "role": "system",
                    "content": "\n\n".join(system_segments),
                }
                return [merged_sys, *other_messages]
            return other_messages

        # Non-merging path (e.g., native OpenAI with scene prompt or tool suffix)
        result: list[dict[str, Any]] = []
        if scene_prompt:
            result.append({"role": "system", "content": scene_prompt})
        result.extend(other_messages)
        if suffix:
            result.append({"role": "system", "content": suffix})
        return result
