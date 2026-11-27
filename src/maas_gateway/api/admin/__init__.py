"""Control-plane /admin/v1 router aggregation guarded by Admin Master Token."""

from fastapi import APIRouter, Depends

from maas_gateway.api.admin.auth import router as auth_router
from maas_gateway.api.admin.billing import router as billing_router
from maas_gateway.api.admin.cost_centers import router as cost_centers_router
from maas_gateway.api.admin.keys import router as keys_router
from maas_gateway.api.admin.models import router as models_router
from maas_gateway.api.admin.policies import router as policies_router
from maas_gateway.api.admin.tenants import router as tenants_router
from maas_gateway.api.admin.traces import router as traces_router
from maas_gateway.api.deps import require_admin, require_admin_api_key

admin_router = APIRouter(prefix="/admin/v1")
admin_router.include_router(auth_router)
admin_router.include_router(models_router, dependencies=[Depends(require_admin)])
admin_router.include_router(policies_router, dependencies=[Depends(require_admin)])
admin_router.include_router(billing_router, dependencies=[Depends(require_admin)])
admin_router.include_router(traces_router, dependencies=[Depends(require_admin)])
admin_router.include_router(tenants_router, dependencies=[Depends(require_admin_api_key)])
admin_router.include_router(cost_centers_router, dependencies=[Depends(require_admin_api_key)])
admin_router.include_router(keys_router, dependencies=[Depends(require_admin_api_key)])

__all__ = ["admin_router"]
