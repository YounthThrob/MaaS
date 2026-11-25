"""Model Registry module public exports (model-registry)."""

from maas_gateway.modules.registry.health import (
    HttpUpstreamProber,
    ModelHealthChecker,
    ModelHealthTracker,
    ProbeOutcome,
    UpstreamProber,
)
from maas_gateway.modules.registry.loader import RegistryConfigError
from maas_gateway.modules.registry.schemas import (
    ComplianceLevel,
    DeploymentType,
    HealthStatus,
    ModelCapabilities,
    ModelCreateRequest,
    ModelHealthCheckResult,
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
    "HttpUpstreamProber",
    "ModelCapabilities",
    "ModelCreateRequest",
    "ModelHealthCheckResult",
    "ModelHealthChecker",
    "ModelHealthTracker",
    "ModelListQuery",
    "ModelListResponse",
    "ModelRecord",
    "ModelResponse",
    "ModelUpdateRequest",
    "OpenAIModelListResponse",
    "OpenAIModelObject",
    "ProbeOutcome",
    "ProviderType",
    "RegistryConfigError",
    "RegistryService",
    "UpstreamProber",
]
