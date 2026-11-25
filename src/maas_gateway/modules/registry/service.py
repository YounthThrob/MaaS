"""Model Registry service with atomic in-memory read-only snapshot (REG-06)."""

import asyncio
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.core.clock import Clock
from maas_gateway.core.errors import ConflictError, InvalidRequestError, NotFoundError
from maas_gateway.core.logging import get_logger
from maas_gateway.modules.registry.loader import load_models_config
from maas_gateway.modules.registry.repository import RegistryRepository
from maas_gateway.modules.registry.schemas import (
    ComplianceLevel,
    HealthStatus,
    ModelCreateRequest,
    ModelListQuery,
    ModelListResponse,
    ModelRecord,
    ModelResponse,
    ModelUpdateRequest,
    decode_model_cursor,
    encode_model_cursor,
)

_COMPLIANCE_RANK: dict[ComplianceLevel, int] = {
    ComplianceLevel.L1_PUBLIC: 1,
    ComplianceLevel.L2_INTERNAL: 2,
    ComplianceLevel.L3_CONFIDENTIAL: 3,
}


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

    async def _reload_snapshot_locked(self) -> tuple[ModelRecord, ...]:
        all_records = await self._repo.list_all()
        self._replace_snapshot(all_records)
        return self._snapshot_list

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
            return await self._reload_snapshot_locked()

    def get_model(self, model_id: str) -> ModelRecord | None:
        """O(1) hot-path model lookup from the immutable in-memory snapshot."""
        return self._snapshot_map.get(model_id)

    def list_models(self) -> tuple[ModelRecord, ...]:
        """Return an immutable tuple of all registered models from the in-memory snapshot."""
        return self._snapshot_list

    def list_accessible_models(
        self,
        allowed_models: Sequence[str],
        max_compliance_level: str,
    ) -> list[ModelRecord]:
        """Filter in-memory snapshot by active health, allowed_models, and max compliance level."""
        if not allowed_models:
            return []
        max_rank = _COMPLIANCE_RANK[ComplianceLevel(max_compliance_level)]
        allow_all = "*" in allowed_models
        allowed_set = set(allowed_models)
        return [
            model
            for model in self._snapshot_list
            if model.health_status is HealthStatus.ACTIVE
            and (allow_all or model.model_id in allowed_set)
            and _COMPLIANCE_RANK[model.compliance_level] <= max_rank
        ]

    async def create_model(self, payload: ModelCreateRequest) -> ModelRecord:
        """Register a new model and atomically refresh the in-memory snapshot."""
        async with self._write_lock:
            if await self._repo.get_by_id(payload.model_id) is not None:
                raise ConflictError(
                    f"Model '{payload.model_id}' already exists",
                    code="model_already_exists",
                )
            try:
                created = await self._repo.create(payload.to_record())
            except IntegrityError as exc:
                raise ConflictError(
                    f"Model '{payload.model_id}' already exists",
                    code="model_already_exists",
                ) from exc
            await self._reload_snapshot_locked()

        self._logger.info("registry_model_created", model_id=created.model_id)
        return created

    async def get_model_detail(self, model_id: str) -> ModelRecord:
        """Fetch a single model from persistent storage or raise 404."""
        record = await self._repo.get_by_id(model_id)
        if record is None:
            raise NotFoundError(
                f"Model '{model_id}' not found",
                code="model_not_found",
            )
        return record

    async def list_models_paginated(self, query: ModelListQuery) -> ModelListResponse:
        """Return a filtered, cursor-paginated list of persisted models."""
        after_model_id = decode_model_cursor(query.cursor) if query.cursor is not None else None
        items, has_more = await self._repo.list_paginated(
            limit=query.limit,
            after_model_id=after_model_id,
            status=query.status,
            provider=query.provider,
            deployment_type=query.deployment_type,
            compliance_level=query.compliance_level,
        )
        next_cursor = encode_model_cursor(items[-1].model_id) if has_more and items else None
        return ModelListResponse(
            data=[ModelResponse.from_record(item) for item in items],
            has_more=has_more,
            next_cursor=next_cursor,
        )

    async def update_model(self, model_id: str, payload: ModelUpdateRequest) -> ModelRecord:
        """Partially update an existing model and atomically refresh the in-memory snapshot."""
        updates = payload.model_dump(exclude_unset=True)
        async with self._write_lock:
            existing = await self._repo.get_by_id(model_id)
            if existing is None:
                raise NotFoundError(
                    f"Model '{model_id}' not found",
                    code="model_not_found",
                )

            merged = existing.model_dump()
            merged.update(updates)
            try:
                validated = ModelRecord.model_validate(merged)
            except ValidationError as exc:
                first_msg = exc.errors()[0].get("msg", "Invalid model update")
                raise InvalidRequestError(str(first_msg), code="invalid_request") from exc

            updated = await self._repo.update(model_id, validated)
            if updated is None:
                raise NotFoundError(
                    f"Model '{model_id}' not found",
                    code="model_not_found",
                )
            await self._reload_snapshot_locked()

        self._logger.info("registry_model_updated", model_id=model_id)
        return updated

    async def apply_health_status(
        self,
        model_id: str,
        new_status: HealthStatus,
    ) -> HealthStatus | None:
        """Apply an automated health_status transition unless model is disabled or deleted."""
        async with self._write_lock:
            current = await self._repo.get_by_id(model_id)
            if current is None:
                await self._reload_snapshot_locked()
                return None
            if current.health_status is HealthStatus.DISABLED:
                await self._reload_snapshot_locked()
                return HealthStatus.DISABLED
            if current.health_status is new_status:
                return current.health_status

            updated = await self._repo.update_health_status_if_eligible(model_id, new_status)
            if not updated:
                refreshed = await self._repo.get_by_id(model_id)
                await self._reload_snapshot_locked()
                return refreshed.health_status if refreshed is not None else None

            await self._reload_snapshot_locked()
            return new_status

    async def delete_model(self, model_id: str) -> None:
        """Delete a model and atomically refresh the in-memory snapshot."""
        async with self._write_lock:
            deleted = await self._repo.delete(model_id)
            if not deleted:
                raise NotFoundError(
                    f"Model '{model_id}' not found",
                    code="model_not_found",
                )
            await self._reload_snapshot_locked()

        self._logger.info("registry_model_deleted", model_id=model_id)
