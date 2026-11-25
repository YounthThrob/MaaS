"""FastAPI application factory and lifespan management for MaaS Gateway."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from maas_gateway import __version__
from maas_gateway.api.health import router as health_router
from maas_gateway.api.middleware import TraceIdMiddleware
from maas_gateway.core.clock import Clock, SystemClock
from maas_gateway.core.config import Settings
from maas_gateway.core.db import create_engine_and_sessionmaker
from maas_gateway.core.errors import register_exception_handlers
from maas_gateway.core.logging import configure_logging


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """Create and configure a MaaS Gateway FastAPI application instance."""
    app_settings = settings or Settings()
    app_clock = clock or SystemClock()
    configure_logging(app_settings.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        engine, session_factory = create_engine_and_sessionmaker(app_settings.database_url)
        application.state.db_engine = engine
        application.state.session_factory = session_factory
        try:
            yield
        finally:
            await engine.dispose()

    application = FastAPI(
        title="MaaS Gateway",
        version=__version__,
        lifespan=lifespan,
    )
    application.state.settings = app_settings
    application.state.clock = app_clock

    application.add_middleware(TraceIdMiddleware)
    register_exception_handlers(application)
    application.include_router(health_router)

    return application


app = create_app()
