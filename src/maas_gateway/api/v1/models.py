"""Data-plane OpenAI-compatible GET /v1/models endpoint (GW-03, REG Scenario 1)."""

from datetime import datetime
from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request

from maas_gateway.api.deps import authenticate_virtual_key, get_registry_service
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.gateway import AuthContext
from maas_gateway.modules.registry import (
    OpenAIModelListResponse,
    OpenAIModelObject,
    RegistryService,
)

router = APIRouter(tags=["v1-models"])
_logger = get_logger("maas_gateway.v1.models")


@router.get("/models", response_model=OpenAIModelListResponse)
async def list_v1_models(
    request: Request,
    auth: Annotated[AuthContext, Depends(authenticate_virtual_key)],
    registry: Annotated[RegistryService, Depends(get_registry_service)],
) -> OpenAIModelListResponse:
    """Return active, authorized, compliance-compatible models in OpenAI format."""
    models = registry.list_accessible_models(
        allowed_models=auth.allowed_models,
        max_compliance_level=auth.max_compliance_level.value,
    )
    fallback_dt = cast(datetime, request.app.state.started_at)
    data = [
        OpenAIModelObject(
            id=model.model_id,
            created=int((model.created_at or fallback_dt).timestamp()),
            owned_by=model.provider.value,
        )
        for model in models
    ]
    _logger.info("v1_models_listed", count=len(data))
    return OpenAIModelListResponse(data=data)
