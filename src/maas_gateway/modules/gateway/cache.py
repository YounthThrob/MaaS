"""Bounded in-memory LRU+TTL cache for authenticated virtual API keys (GW-02, GW-03)."""

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta

from maas_gateway.core.clock import Clock
from maas_gateway.modules.gateway.schemas import AuthContext


@dataclass(frozen=True)
class CachedKeyEntry:
    """Cached auth context and expiry metadata (never stores plaintext keys)."""

    auth_context: AuthContext
    key_hash: str
    expires_at: datetime | None
    cached_until: datetime


class VirtualKeyCache:
    """In-memory bounded LRU+TTL cache with O(1) key_id and tenant_id invalidation."""

    def __init__(
        self,
        clock: Clock,
        *,
        ttl_seconds: int = 60,
        max_size: int = 10000,
    ) -> None:
        self._clock = clock
        self._ttl = timedelta(seconds=ttl_seconds)
        self._max_size = max_size
        self._entries: OrderedDict[str, CachedKeyEntry] = OrderedDict()
        self._key_id_index: dict[str, str] = {}
        self._tenant_index: dict[str, set[str]] = {}

    def _remove_hash(self, key_hash: str) -> None:
        entry = self._entries.pop(key_hash, None)
        if entry is None:
            return
        self._key_id_index.pop(entry.auth_context.key_id, None)
        tenant_hashes = self._tenant_index.get(entry.auth_context.tenant_id)
        if tenant_hashes is not None:
            tenant_hashes.discard(key_hash)
            if not tenant_hashes:
                self._tenant_index.pop(entry.auth_context.tenant_id, None)

    def get(self, key_hash: str) -> CachedKeyEntry | None:
        """Fetch a non-expired cache entry and refresh its LRU position."""
        entry = self._entries.get(key_hash)
        if entry is None:
            return None
        now = self._clock.now()
        if entry.cached_until <= now:
            self._remove_hash(key_hash)
            return None
        self._entries.move_to_end(key_hash)
        return entry

    def put(
        self,
        key_hash: str,
        auth_context: AuthContext,
        expires_at: datetime | None,
    ) -> None:
        """Insert or update an entry, enforcing max_size via LRU eviction."""
        if key_hash in self._entries:
            self._remove_hash(key_hash)
        while len(self._entries) >= self._max_size:
            oldest_hash = next(iter(self._entries))
            self._remove_hash(oldest_hash)

        entry = CachedKeyEntry(
            auth_context=auth_context,
            key_hash=key_hash,
            expires_at=expires_at,
            cached_until=self._clock.now() + self._ttl,
        )
        self._entries[key_hash] = entry
        self._key_id_index[auth_context.key_id] = key_hash
        self._tenant_index.setdefault(auth_context.tenant_id, set()).add(key_hash)

    def invalidate_by_key_hash(self, key_hash: str) -> None:
        """Remove a single entry by key_hash."""
        self._remove_hash(key_hash)

    def invalidate_by_key_id(self, key_id: str) -> None:
        """Remove a single entry in O(1) by key_id."""
        key_hash = self._key_id_index.get(key_id)
        if key_hash is not None:
            self._remove_hash(key_hash)

    def invalidate_by_tenant_id(self, tenant_id: str) -> None:
        """Remove all cached keys belonging to a tenant."""
        hashes = list(self._tenant_index.get(tenant_id, ()))
        for key_hash in hashes:
            self._remove_hash(key_hash)

    def clear(self) -> None:
        """Clear all entries and secondary indexes."""
        self._entries.clear()
        self._key_id_index.clear()
        self._tenant_index.clear()

    def __len__(self) -> int:
        return len(self._entries)
