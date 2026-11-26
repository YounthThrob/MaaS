"""Async Redis client factory and graceful lifecycle management (GW-04, AGENTS.md §3)."""

from typing import Any

from redis.asyncio import Redis


def create_redis_client(redis_url: str) -> Redis:
    """Create an async redis.asyncio.Redis client decoded as UTF-8 strings."""
    return Redis.from_url(redis_url, decode_responses=True)


async def close_redis_client(client: Any | None) -> None:  # Any: optional Redis client
    """Gracefully close an async Redis client if present."""
    if client is None:
        return
    await client.aclose()
