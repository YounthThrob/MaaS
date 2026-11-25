"""FastAPI application factory and lifespan management for MaaS Gateway."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from maas_gateway import __version__
from maas_gateway.api.admin import admin_router
from maas_gateway.api.health import router as health_router
from maas_gateway.api.middleware import TraceIdMiddleware
from maas_gateway.api.v1 import v1_router
from maas_gateway.core.clock import Clock, SystemClock
from maas_gateway.core.config import Settings
from maas_gateway.core.db import create_engine_and_sessionmaker
from maas_gateway.core.errors import register_exception_handlers
from maas_gateway.core.logging import configure_logging
from maas_gateway.modules.gateway import GatewayService, VirtualKeyCache
from maas_gateway.modules.registry import RegistryService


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
        registry_service = RegistryService(session_factory, app_clock)
        auth_cache = VirtualKeyCache(
            app_clock,
            ttl_seconds=app_settings.auth_cache_ttl_seconds,
            max_size=app_settings.auth_cache_max_size,
        )
        gateway_service = GatewayService(
            session_factory,
            app_clock,
            app_settings.key_hash_salt.get_secret_value(),
            auth_cache=auth_cache,
        )
        try:
            if app_settings.models_config:
                await registry_service.sync_from_config(Path(app_settings.models_config))
            else:
                await registry_service.refresh_snapshot()
            application.state.registry_service = registry_service
            application.state.auth_cache = auth_cache
            application.state.gateway_service = gateway_service
            application.state.started_at = app_clock.now()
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
    application.state.started_at = app_clock.now()

    application.add_middleware(TraceIdMiddleware)
    register_exception_handlers(application)
    application.include_router(health_router)
    application.include_router(admin_router)
    application.include_router(v1_router)

    return application


app = create_app()
