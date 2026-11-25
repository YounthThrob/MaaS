"""YAML configuration loader and validator for Model Registry (REG-06)."""

from pathlib import Path

import yaml
from pydantic import ValidationError

from maas_gateway.modules.registry.schemas import ModelRecord, ModelsConfigFile


class RegistryConfigError(ValueError):
    """Raised when config/models.yaml cannot be read, parsed, or validated."""


def load_models_config(path: Path) -> list[ModelRecord]:
    """Load and strictly validate model definitions from a YAML file."""
    if not path.is_file():
        raise RegistryConfigError(f"Models config file not found: {path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
        raw_data = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise RegistryConfigError(f"Failed to parse YAML models config '{path}': {exc}") from exc

    if raw_data is None:
        raw_data = {"models": []}

    if not isinstance(raw_data, dict):
        raise RegistryConfigError(
            f"Invalid models config '{path}': root YAML element must be a mapping"
        )

    try:
        parsed = ModelsConfigFile.model_validate(raw_data)
    except ValidationError as exc:
        raise RegistryConfigError(f"Invalid models config '{path}': {exc}") from exc

    return list(parsed.models)
