"""Control-plane CRUD endpoints for Model Registry (/admin/v1/models)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from maas_gateway.api.deps import get_health_checker, get_registry_service
from maas_gateway.modules.registry import (
    ModelCreateRequest,
    ModelHealthChecker,
    ModelHealthCheckResult,
    ModelListQuery,
    ModelListResponse,
    ModelResponse,
    ModelUpdateRequest,
    RegistryService,
)

router = APIRouter(prefix="/models", tags=["admin-models"])


@router.post("", response_model=ModelResponse, status_code=status.HTTP_201_CREATED)
async def create_model(
    payload: ModelCreateRequest,
    registry: Annotated[RegistryService, Depends(get_registry_service)],
) -> ModelResponse:
    """Register a new model and hot-reload the in-memory snapshot."""
    record = await registry.create_model(payload)
    return ModelResponse.from_record(record)


@router.get("", response_model=ModelListResponse)
async def list_models(
    query: Annotated[ModelListQuery, Query()],
    registry: Annotated[RegistryService, Depends(get_registry_service)],
) -> ModelListResponse:
    """List registered models with cursor pagination and attribute filters."""
    return await registry.list_models_paginated(query)


@router.get("/{model_id}", response_model=ModelResponse)
async def get_model(
    model_id: str,
    registry: Annotated[RegistryService, Depends(get_registry_service)],
) -> ModelResponse:
    """Retrieve metadata for a single registered model."""
    record = await registry.get_model_detail(model_id)
    return ModelResponse.from_record(record)


@router.patch("/{model_id}", response_model=ModelResponse)
async def update_model(
    model_id: str,
    payload: ModelUpdateRequest,
    registry: Annotated[RegistryService, Depends(get_registry_service)],
) -> ModelResponse:
    """Partially update a registered model and hot-reload the in-memory snapshot."""
    record = await registry.update_model(model_id, payload)
    return ModelResponse.from_record(record)


@router.delete("/{model_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_model(
    model_id: str,
    registry: Annotated[RegistryService, Depends(get_registry_service)],
) -> Response:
    """Delete a registered model and hot-reload the in-memory snapshot."""
    await registry.delete_model(model_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{model_id}/healthcheck", response_model=ModelHealthCheckResult)
async def trigger_model_healthcheck(
    model_id: str,
    checker: Annotated[ModelHealthChecker, Depends(get_health_checker)],
) -> ModelHealthCheckResult:
    """Trigger an on-demand upstream health probe for a single registered model (REG-05)."""
    return await checker.check_model(model_id)
