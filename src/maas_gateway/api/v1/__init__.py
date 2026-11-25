"""Data-plane /v1 router aggregation."""

from fastapi import APIRouter

from maas_gateway.api.v1.chat import router as chat_router
from maas_gateway.api.v1.models import router as models_router

v1_router = APIRouter(prefix="/v1")
v1_router.include_router(models_router)
v1_router.include_router(chat_router)

__all__ = ["v1_router"]
