"""Structured JSON logging configuration via structlog."""

import logging
from typing import cast

import structlog


def configure_logging(log_level: str = "INFO") -> None:
    """Configure structlog for structured JSON output with contextvars support."""
    level = getattr(logging, log_level.upper(), logging.INFO)
    logging.basicConfig(level=level, format="%(message)s")

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )


def get_logger(name: str | None = None) -> structlog.typing.FilteringBoundLogger:
    """Return a typed structlog bound logger."""
    logger = structlog.get_logger(name) if name is not None else structlog.get_logger()
    return cast(structlog.typing.FilteringBoundLogger, logger)
