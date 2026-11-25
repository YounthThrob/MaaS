"""Liveness health check endpoint (PRD §5.1)."""

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
async def health_check() -> dict[str, str]:
    """Return lightweight gateway liveness status without authentication."""
    return {"status": "ok"}
