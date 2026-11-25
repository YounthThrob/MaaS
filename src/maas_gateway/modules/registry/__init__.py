"""Model Registry module public exports (model-registry)."""

from maas_gateway.modules.registry.loader import RegistryConfigError
from maas_gateway.modules.registry.schemas import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCapabilities,
    ModelCreateRequest,
    ModelListQuery,
    ModelListResponse,
    ModelRecord,
    ModelResponse,
    ModelUpdateRequest,
    OpenAIModelListResponse,
    OpenAIModelObject,
    ProviderType,
)
from maas_gateway.modules.registry.service import RegistryService

__all__ = [
    "ComplianceLevel",
    "DeploymentType",
    "HealthStatus",
    "ModelCapabilities",
    "ModelCreateRequest",
    "ModelListQuery",
    "ModelListResponse",
    "ModelRecord",
    "ModelResponse",
    "ModelUpdateRequest",
    "OpenAIModelListResponse",
    "OpenAIModelObject",
    "ProviderType",
    "RegistryConfigError",
    "RegistryService",
]
