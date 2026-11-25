"""Control-plane /admin/v1 router aggregation guarded by require_admin."""

from fastapi import APIRouter, Depends

from maas_gateway.api.admin.models import router as models_router
from maas_gateway.api.deps import require_admin

admin_router = APIRouter(
    prefix="/admin/v1",
    dependencies=[Depends(require_admin)],
)
admin_router.include_router(models_router)

__all__ = ["admin_router"]
