"""Model Registry service with atomic in-memory read-only snapshot (REG-06)."""

import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.core.clock import Clock
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.registry.loader import load_models_config
from maas_gateway.modules.registry.repository import RegistryRepository
from maas_gateway.modules.registry.schemas import ModelRecord


class RegistryService:
    """Public entrypoint for Model Registry operations and zero-DB-IO snapshot reads."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
    ) -> None:
        self._repo = RegistryRepository(session_factory, clock)
        self._write_lock = asyncio.Lock()
        self._snapshot_map: Mapping[str, ModelRecord] = MappingProxyType({})
        self._snapshot_list: tuple[ModelRecord, ...] = ()
        self._logger = get_logger("maas_gateway.registry")

    def _replace_snapshot(self, records: Sequence[ModelRecord]) -> None:
        ordered = tuple(sorted(records, key=lambda item: item.model_id))
        mapping = MappingProxyType({item.model_id: item for item in ordered})
        self._snapshot_list = ordered
        self._snapshot_map = mapping

    async def sync_from_config(self, config_path: Path) -> tuple[ModelRecord, ...]:
        """Load YAML config off the event loop, upsert into DB, and refresh snapshot."""
        models = await asyncio.to_thread(load_models_config, config_path)
        async with self._write_lock:
            all_records = await self._repo.upsert_many(models)
            self._replace_snapshot(all_records)
        self._logger.info(
            "registry_config_synced",
            config_path=str(config_path),
            synced_count=len(models),
            total_count=len(self._snapshot_list),
        )
        return self._snapshot_list

    async def refresh_snapshot(self) -> tuple[ModelRecord, ...]:
        """Reload all models from persistence and atomically replace the read-only snapshot."""
        async with self._write_lock:
            all_records = await self._repo.list_all()
            self._replace_snapshot(all_records)
        return self._snapshot_list

    def get_model(self, model_id: str) -> ModelRecord | None:
        """O(1) hot-path model lookup from the immutable in-memory snapshot."""
        return self._snapshot_map.get(model_id)

    def list_models(self) -> tuple[ModelRecord, ...]:
        """Return an immutable tuple of all registered models from the in-memory snapshot."""
        return self._snapshot_list
