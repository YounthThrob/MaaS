"""Liveness and readiness health check endpoints (PRD §5.1, NFR Deployment Elasticity)."""

from fastapi import APIRouter, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from maas_gateway.core.logging import get_logger

router = APIRouter(tags=["health"])
_logger = get_logger("maas_gateway.health")


@router.get("/health")
async def health_check() -> dict[str, str]:
    """Return lightweight gateway liveness status without authentication."""
    return {"status": "ok"}


@router.get("/health/ready")
async def readiness_check(request: Request) -> JSONResponse:
    """Verify database connectivity for container/Kubernetes readiness probes."""
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "not_ready", "database": "error"},
        )
    try:
        async with session_factory() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        _logger.warning("readiness_check_failed", exc_type=type(exc).__name__)
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "not_ready", "database": "error"},
        )
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={"status": "ready", "database": "ok"},
    )
