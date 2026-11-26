"""Async SQLAlchemy 2.0 database engine, session factory, and declarative base."""

from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import Numeric, TypeDecorator
from sqlalchemy.engine import Dialect, make_url
from sqlalchemy.ext.asyncio import (
    AsyncAttrs,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class DecimalNumeric(TypeDecorator[Decimal]):
    """Cross-database Numeric(18, 8) preserving exact Decimal precision on SQLite & PostgreSQL."""

    impl = Numeric(18, 8, asdecimal=True)
    cache_ok = True

    def process_bind_param(self, value: Decimal | None, dialect: Dialect) -> Any:  # Any: driver val
        if value is None:
            return None
        if dialect.name == "sqlite":
            return format(value, "f")
        return value

    def process_result_value(self, value: Any, dialect: Dialect) -> Decimal | None:  # Any: raw val
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value
        return Decimal(str(value))


class Base(AsyncAttrs, DeclarativeBase):
    """Shared declarative base for all MaaS Gateway ORM models."""


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    """Create parent directory for file-backed SQLite databases if missing."""
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite":
        return
    db_path = url.database
    if not db_path or db_path == ":memory:" or db_path.startswith("file:"):
        return
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)


def build_engine_kwargs(
    database_url: str,
    *,
    echo: bool = False,
    pool_size: int = 10,
    max_overflow: int = 20,
    pool_pre_ping: bool = True,
) -> dict[str, Any]:  # Any: SQLAlchemy create_async_engine keyword arguments
    """Build dialect-appropriate async engine kwargs (enables pooling on PostgreSQL, not SQLite)."""
    kwargs: dict[str, Any] = {"echo": echo, "future": True}
    if make_url(database_url).get_backend_name() != "sqlite":
        kwargs["pool_size"] = pool_size
        kwargs["max_overflow"] = max_overflow
        kwargs["pool_pre_ping"] = pool_pre_ping
    return kwargs


def create_engine_and_sessionmaker(
    database_url: str,
    *,
    echo: bool = False,
    pool_size: int = 10,
    max_overflow: int = 20,
    pool_pre_ping: bool = True,
) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    """Create an async SQLAlchemy engine and session factory."""
    _ensure_sqlite_parent_dir(database_url)
    kwargs = build_engine_kwargs(
        database_url,
        echo=echo,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=pool_pre_ping,
    )
    engine = create_async_engine(database_url, **kwargs)
    session_factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    return engine, session_factory
