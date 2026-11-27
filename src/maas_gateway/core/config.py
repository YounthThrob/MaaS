"""Application configuration loaded via environment variables."""

from typing import Any, Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """MaaS Gateway runtime settings (all env vars prefixed with MAAS_)."""

    model_config = SettingsConfigDict(
        env_prefix="MAAS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: str = Field(default="dev", description="Runtime environment: dev | test | prod")
    host: str = Field(default="0.0.0.0", description="Bind host")  # noqa: S104
    port: int = Field(default=8080, ge=1, le=65535, description="Bind port")
    log_level: str = Field(default="INFO", description="Logging level")
    cors_allow_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:5173", "http://127.0.0.1:5173"],
        description="Allowed CORS origins for browser admin console access",
    )

    database_url: str = Field(
        default="sqlite+aiosqlite:///./data/maas.db",
        description="Async SQLAlchemy database URL",
    )
    db_pool_size: int = Field(
        default=10,
        ge=1,
        description="SQLAlchemy connection pool size for PostgreSQL (ignored on SQLite)",
    )
    db_max_overflow: int = Field(
        default=20,
        ge=0,
        description="SQLAlchemy max overflow connections for PostgreSQL (ignored on SQLite)",
    )
    db_pool_pre_ping: bool = Field(
        default=True,
        description="Enable SQLAlchemy pool_pre_ping for PostgreSQL (ignored on SQLite)",
    )
    redis_url: str = Field(
        default="",
        description="Redis URL; empty falls back to in-memory implementation",
    )

    admin_master_token: SecretStr = Field(
        default=SecretStr("change-me"),
        description="Master bearer token for /admin/v1 endpoints",
    )
    admin_bootstrap_username: str = Field(
        default="admin",
        description="Initial super_admin username seeded when admin_users table is empty",
    )
    admin_bootstrap_password: SecretStr = Field(
        default=SecretStr("admin123"),
        description="Initial super_admin password seeded when admin_users table is empty",
    )
    admin_bootstrap_display_name: str = Field(
        default="林默",
        description="Initial super_admin display name",
    )
    admin_session_ttl_seconds: int = Field(
        default=28800,
        ge=60,
        description="Admin console session TTL in seconds when remember_me=true (default 8h)",
    )
    admin_short_session_ttl_seconds: int = Field(
        default=7200,
        ge=60,
        description="Admin console session TTL in seconds when remember_me=false (default 2h)",
    )
    key_hash_salt: SecretStr = Field(
        default=SecretStr("change-me"),
        description="Salt for hashing virtual API keys",
    )

    models_config: str = Field(
        default="config/models.yaml",
        description="Path to initial model registry YAML config",
    )

    auth_cache_ttl_seconds: int = Field(
        default=60,
        ge=1,
        description="In-memory virtual key auth cache TTL in seconds",
    )
    auth_cache_max_size: int = Field(
        default=10000,
        ge=1,
        description="Maximum entries in the in-memory virtual key auth cache",
    )

    upstream_connect_timeout: float = Field(
        default=5.0,
        gt=0,
        description="Upstream httpx connect timeout in seconds",
    )
    upstream_read_timeout: float = Field(
        default=60.0,
        gt=0,
        description="Upstream httpx read timeout in seconds",
    )
    upstream_stream_read_timeout: float = Field(
        default=120.0,
        gt=0,
        description="Upstream httpx per-chunk read timeout for SSE streams in seconds",
    )
    upstream_write_timeout: float = Field(
        default=10.0,
        gt=0,
        description="Upstream httpx write timeout in seconds",
    )
    upstream_pool_timeout: float = Field(
        default=5.0,
        gt=0,
        description="Upstream httpx connection pool timeout in seconds",
    )
    upstream_max_connections: int = Field(
        default=200,
        ge=1,
        description="Upstream httpx max total connections",
    )
    upstream_max_keepalive_connections: int = Field(
        default=50,
        ge=1,
        description="Upstream httpx max keepalive connections",
    )

    rate_limit_backend: Literal["memory", "redis", "auto"] = Field(
        default="auto",
        description="Rate limiter backend: auto (Redis when MAAS_REDIS_URL set) | memory | redis",
    )
    rate_limit_window_seconds: int = Field(
        default=60,
        ge=1,
        description="Sliding window duration in seconds for RPM/TPM rate limiting",
    )
    default_rpm_limit: int | None = Field(
        default=None,
        ge=1,
        description="Optional fallback RPM limit when a virtual key does not specify rpm_limit",
    )
    default_tpm_limit: int | None = Field(
        default=None,
        ge=1,
        description="Optional fallback TPM limit when a virtual key does not specify tpm_limit",
    )

    tool_call_fallback_mode: Literal["error", "prompt_json"] = Field(
        default="error",
        description="Fallback behavior when tools are sent to a model with tool_calling=false",
    )
    scene_system_prompts: dict[str, str] = Field(
        default_factory=dict,
        description="Mapping from X-Maas-Scene name to system prompt template prefix",
    )
    adapter_validate_structured_output: bool = Field(
        default=False,
        description="Validate non-streaming JSON output when response_format requests JSON",
    )
    adapter_vllm_guided_decoding_mode: Literal["response_format", "guided_json"] = Field(
        default="response_format",
        description="vLLM structured output mode: response_format (v0.6+) or guided_json",
    )
    adapter_reasoning_mode: Literal["separate", "strip", "passthrough"] = Field(
        default="separate",
        description="Reasoning content handling: separate | strip | passthrough (ADP-05)",
    )

    healthcheck_enabled: bool = Field(
        default=True,
        description="Enable background periodic upstream model health checks",
    )
    healthcheck_interval_seconds: float = Field(
        default=30.0,
        gt=0,
        description="Interval in seconds between background model health check rounds",
    )
    healthcheck_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        description="Per-request timeout in seconds for upstream health probes",
    )
    healthcheck_failure_threshold: int = Field(
        default=3,
        ge=1,
        description="Consecutive probe failures before marking an active model degraded",
    )
    healthcheck_recovery_threshold: int = Field(
        default=1,
        ge=1,
        description="Consecutive probe successes before recovering a degraded model to active",
    )
    healthcheck_concurrency: int = Field(
        default=10,
        ge=1,
        description="Maximum concurrent upstream health probe requests per round",
    )

    router_policy_groups: dict[str, dict[str, Any]] = Field(  # Any: policy group JSON config
        default_factory=dict,
        description="Named virtual routing policy groups mapping to default routing constraints",
    )
    router_max_fallback_retries: int = Field(
        default=2,
        ge=0,
        le=5,
        description="Maximum number of fallback candidate retries after primary upstream failure",
    )
    router_explicit_fallback_enabled: bool = Field(
        default=False,
        description="Allow same-compliance automatic fallback when an explicit model_id is used",
    )

    billing_alert_webhook_url: str = Field(
        default="",
        description="Optional HTTP webhook URL for budget threshold alert notifications",
    )
    billing_alert_thresholds: list[int] = Field(
        default_factory=lambda: [80, 95, 100],
        description="Percentage thresholds triggering deduplicated budget webhook alerts",
    )
    billing_alert_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        description="HTTP timeout in seconds for budget alert webhook delivery",
    )

    safety_moderation_hook_url: str = Field(
        default="",
        description="Optional HTTP guardrail moderation hook URL (SAF-04)",
    )
    safety_moderation_hook_timeout_seconds: float = Field(
        default=2.0,
        gt=0,
        description="HTTP timeout in seconds for external content moderation hook",
    )
    safety_moderation_hook_fail_open: bool = Field(
        default=True,
        description="Allow traffic when external moderation hook fails or times out",
    )

    obs_otlp_endpoint: str = Field(
        default="",
        description="Optional OpenTelemetry OTLP/HTTP trace collector endpoint (OBS-05)",
    )
    obs_otlp_api_key: SecretStr = Field(
        default=SecretStr(""),
        description="Optional Bearer token for OTLP/HTTP trace collector",
    )
    obs_langfuse_host: str = Field(
        default="",
        description="Optional Langfuse host URL for async trace export (OBS-05)",
    )
    obs_langfuse_public_key: str = Field(
        default="",
        description="Langfuse public key for Basic Auth",
    )
    obs_langfuse_secret_key: SecretStr = Field(
        default=SecretStr(""),
        description="Langfuse secret key for Basic Auth",
    )
    obs_exporter_timeout_seconds: float = Field(
        default=5.0,
        gt=0,
        description="HTTP timeout in seconds for external trace exporters",
    )
