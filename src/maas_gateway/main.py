"""FastAPI application factory and lifespan management for MaaS Gateway."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from maas_gateway import __version__
from maas_gateway.api.admin import admin_router
from maas_gateway.api.health import router as health_router
from maas_gateway.api.metrics import router as metrics_router
from maas_gateway.api.middleware import TraceIdMiddleware
from maas_gateway.api.v1 import v1_router
from maas_gateway.core.clock import Clock, SystemClock
from maas_gateway.core.config import Settings
from maas_gateway.core.db import create_engine_and_sessionmaker
from maas_gateway.core.errors import register_exception_handlers
from maas_gateway.core.logging import configure_logging
from maas_gateway.core.redis import close_redis_client, create_redis_client
from maas_gateway.modules.adapters import AdapterService, StructuredOutputConfig
from maas_gateway.modules.billing import BillingService, HttpWebhookNotifier
from maas_gateway.modules.gateway import (
    AdminAuthService,
    GatewayService,
    InMemorySlidingWindowRateLimiter,
    RateLimiter,
    RedisSlidingWindowRateLimiter,
    VirtualKeyCache,
)
from maas_gateway.modules.observability import (
    LangfuseTraceExporter,
    MaasMetrics,
    ObservabilityService,
    OtlpHttpTraceExporter,
    TraceExporter,
)
from maas_gateway.modules.registry import (
    HttpUpstreamProber,
    ModelHealthChecker,
    RegistryService,
)
from maas_gateway.modules.router import RouterService
from maas_gateway.modules.safety import HttpModerationHook, SafetyService
from maas_gateway.pipeline import ChatPipeline


def create_app(
    settings: Settings | None = None,
    clock: Clock | None = None,
) -> FastAPI:
    """Create and configure a MaaS Gateway FastAPI application instance."""
    app_settings = settings or Settings()
    app_clock = clock or SystemClock()
    configure_logging(app_settings.log_level)
    app_metrics = MaasMetrics()

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        engine, session_factory = create_engine_and_sessionmaker(
            app_settings.database_url,
            pool_size=app_settings.db_pool_size,
            max_overflow=app_settings.db_max_overflow,
            pool_pre_ping=app_settings.db_pool_pre_ping,
        )
        application.state.db_engine = engine
        application.state.session_factory = session_factory
        registry_service = RegistryService(session_factory, app_clock)
        auth_cache = VirtualKeyCache(
            app_clock,
            ttl_seconds=app_settings.auth_cache_ttl_seconds,
            max_size=app_settings.auth_cache_max_size,
        )
        redis_client = None
        use_redis = app_settings.rate_limit_backend == "redis" or (
            app_settings.rate_limit_backend == "auto" and bool(app_settings.redis_url)
        )
        if use_redis:
            if not app_settings.redis_url:
                raise ValueError(
                    "MAAS_REDIS_URL must be configured when MAAS_RATE_LIMIT_BACKEND=redis"
                )
            redis_client = create_redis_client(app_settings.redis_url)
            rate_limiter: RateLimiter = RedisSlidingWindowRateLimiter(
                redis_client,
                app_clock,
                window_seconds=app_settings.rate_limit_window_seconds,
            )
        else:
            rate_limiter = InMemorySlidingWindowRateLimiter(
                app_clock,
                window_seconds=app_settings.rate_limit_window_seconds,
            )
        gateway_service = GatewayService(
            session_factory,
            app_clock,
            app_settings.key_hash_salt.get_secret_value(),
            auth_cache=auth_cache,
            rate_limiter=rate_limiter,
            default_rpm_limit=app_settings.default_rpm_limit,
            default_tpm_limit=app_settings.default_tpm_limit,
        )
        admin_auth_service = AdminAuthService(
            session_factory,
            app_clock,
            app_settings.key_hash_salt.get_secret_value(),
            session_ttl_seconds=app_settings.admin_session_ttl_seconds,
            short_session_ttl_seconds=app_settings.admin_short_session_ttl_seconds,
        )
        http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=app_settings.upstream_connect_timeout,
                read=app_settings.upstream_read_timeout,
                write=app_settings.upstream_write_timeout,
                pool=app_settings.upstream_pool_timeout,
            ),
            limits=httpx.Limits(
                max_connections=app_settings.upstream_max_connections,
                max_keepalive_connections=app_settings.upstream_max_keepalive_connections,
            ),
        )
        adapter_service = AdapterService(
            scene_prompts=app_settings.scene_system_prompts,
            tool_call_fallback_mode=app_settings.tool_call_fallback_mode,
            structured_output_config=StructuredOutputConfig(
                validate_output=app_settings.adapter_validate_structured_output,
                vllm_guided_decoding_mode=app_settings.adapter_vllm_guided_decoding_mode,
            ),
            reasoning_mode=app_settings.adapter_reasoning_mode,
        )
        alert_notifier = (
            HttpWebhookNotifier(
                http_client,
                app_settings.billing_alert_webhook_url,
                timeout_seconds=app_settings.billing_alert_timeout_seconds,
            )
            if app_settings.billing_alert_webhook_url
            else None
        )
        billing_service = BillingService(
            session_factory,
            app_clock,
            alert_notifier=alert_notifier,
            alert_thresholds=app_settings.billing_alert_thresholds,
        )
        trace_exporters: list[TraceExporter] = []
        if app_settings.obs_otlp_endpoint:
            trace_exporters.append(
                OtlpHttpTraceExporter(
                    http_client,
                    app_settings.obs_otlp_endpoint,
                    api_key=app_settings.obs_otlp_api_key.get_secret_value(),
                    timeout_seconds=app_settings.obs_exporter_timeout_seconds,
                )
            )
        if (
            app_settings.obs_langfuse_host
            and app_settings.obs_langfuse_public_key
            and app_settings.obs_langfuse_secret_key.get_secret_value()
        ):
            trace_exporters.append(
                LangfuseTraceExporter(
                    http_client,
                    app_settings.obs_langfuse_host,
                    public_key=app_settings.obs_langfuse_public_key,
                    secret_key=app_settings.obs_langfuse_secret_key.get_secret_value(),
                    timeout_seconds=app_settings.obs_exporter_timeout_seconds,
                )
            )
        observability_service = ObservabilityService(
            session_factory,
            app_clock,
            metrics=app_metrics,
            exporters=trace_exporters,
        )
        router_service = RouterService(
            registry_service,
            policy_groups=app_settings.router_policy_groups,
            explicit_fallback_enabled=app_settings.router_explicit_fallback_enabled,
        )
        moderation_hook = (
            HttpModerationHook(
                http_client,
                app_settings.safety_moderation_hook_url,
                timeout_seconds=app_settings.safety_moderation_hook_timeout_seconds,
                fail_open=app_settings.safety_moderation_hook_fail_open,
            )
            if app_settings.safety_moderation_hook_url
            else None
        )
        safety_service = SafetyService(moderation_hook=moderation_hook)
        chat_pipeline = ChatPipeline(
            registry_service,
            adapter_service,
            http_client,
            router=router_service,
            gateway=gateway_service,
            billing=billing_service,
            observability=observability_service,
            safety=safety_service,
            stream_read_timeout=app_settings.upstream_stream_read_timeout,
            max_fallback_retries=app_settings.router_max_fallback_retries,
        )
        health_prober = HttpUpstreamProber(
            http_client,
            timeout_seconds=app_settings.healthcheck_timeout_seconds,
        )
        health_checker = ModelHealthChecker(
            registry_service,
            health_prober,
            app_clock,
            interval_seconds=app_settings.healthcheck_interval_seconds,
            failure_threshold=app_settings.healthcheck_failure_threshold,
            recovery_threshold=app_settings.healthcheck_recovery_threshold,
            concurrency=app_settings.healthcheck_concurrency,
        )
        try:
            if app_settings.models_config:
                await registry_service.sync_from_config(Path(app_settings.models_config))
            else:
                await registry_service.refresh_snapshot()
            await admin_auth_service.ensure_bootstrap_admin(
                app_settings.admin_bootstrap_username,
                app_settings.admin_bootstrap_password.get_secret_value(),
                app_settings.admin_bootstrap_display_name,
            )
            application.state.registry_service = registry_service
            application.state.auth_cache = auth_cache
            application.state.redis_client = redis_client
            application.state.rate_limiter = rate_limiter
            application.state.gateway_service = gateway_service
            application.state.admin_auth_service = admin_auth_service
            application.state.http_client = http_client
            application.state.adapter_service = adapter_service
            application.state.router_service = router_service
            application.state.safety_service = safety_service
            application.state.billing_service = billing_service
            application.state.observability_service = observability_service
            application.state.chat_pipeline = chat_pipeline
            application.state.health_checker = health_checker
            application.state.started_at = app_clock.now()
            billing_service.start()
            observability_service.start()
            if app_settings.healthcheck_enabled:
                health_checker.start()
            yield
        finally:
            await health_checker.stop()
            await observability_service.stop()
            await billing_service.stop()
            await http_client.aclose()
            await close_redis_client(redis_client)
            await engine.dispose()

    application = FastAPI(
        title="MaaS Gateway",
        version=__version__,
        lifespan=lifespan,
    )
    application.state.settings = app_settings
    application.state.clock = app_clock
    application.state.metrics = app_metrics
    application.state.started_at = app_clock.now()

    application.add_middleware(TraceIdMiddleware)
    if app_settings.cors_allow_origins:
        application.add_middleware(
            CORSMiddleware,
            allow_origins=app_settings.cors_allow_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=[
                "X-Maas-Trace-Id",
                "X-Maas-Model-Used",
                "X-Maas-Route-Reason",
                "X-Maas-Fallback-Used",
                "X-Maas-Safety-Action",
                "Retry-After",
            ],
        )
    register_exception_handlers(application)
    application.include_router(health_router)
    application.include_router(metrics_router)
    application.include_router(admin_router)
    application.include_router(v1_router)

    return application


app = create_app()
