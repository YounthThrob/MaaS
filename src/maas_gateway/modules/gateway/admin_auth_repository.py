"""Async SQLAlchemy repository for admin_users and admin_sessions (GW-02)."""

from datetime import datetime

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from maas_gateway.modules.gateway.models import AdminSessionORM, AdminUserORM


class AdminAuthRepository:
    """Data-access layer for control-plane admin accounts and revocable sessions."""

    async def count_users(self, session: AsyncSession) -> int:
        stmt = select(func.count()).select_from(AdminUserORM)
        result = await session.execute(stmt)
        return int(result.scalar_one())

    async def get_user_by_username(
        self,
        session: AsyncSession,
        username: str,
    ) -> AdminUserORM | None:
        stmt = select(AdminUserORM).where(AdminUserORM.username == username)
        result = await session.execute(stmt)
        return result.scalar_one_or_none()

    async def get_user_by_id(
        self,
        session: AsyncSession,
        user_id: str,
    ) -> AdminUserORM | None:
        return await session.get(AdminUserORM, user_id)

    async def create_user(
        self,
        session: AsyncSession,
        user: AdminUserORM,
    ) -> AdminUserORM:
        session.add(user)
        await session.flush()
        return user

    async def create_session(
        self,
        session: AsyncSession,
        admin_session: AdminSessionORM,
    ) -> AdminSessionORM:
        session.add(admin_session)
        await session.flush()
        return admin_session

    async def get_session_with_user_by_token_hash(
        self,
        session: AsyncSession,
        token_hash: str,
    ) -> tuple[AdminSessionORM, AdminUserORM] | None:
        stmt = (
            select(AdminSessionORM, AdminUserORM)
            .join(AdminUserORM, AdminSessionORM.admin_user_id == AdminUserORM.id)
            .where(AdminSessionORM.token_hash == token_hash)
        )
        result = await session.execute(stmt)
        row = result.one_or_none()
        if row is None:
            return None
        return row[0], row[1]

    async def revoke_session_by_id(
        self,
        session: AsyncSession,
        session_id: str,
        revoked_at: datetime,
    ) -> None:
        stmt = (
            update(AdminSessionORM)
            .where(AdminSessionORM.id == session_id, AdminSessionORM.revoked_at.is_(None))
            .values(revoked_at=revoked_at)
        )
        await session.execute(stmt)

    async def revoke_other_sessions(
        self,
        session: AsyncSession,
        admin_user_id: str,
        keep_session_id: str | None,
        revoked_at: datetime,
    ) -> None:
        stmt = update(AdminSessionORM).where(
            AdminSessionORM.admin_user_id == admin_user_id,
            AdminSessionORM.revoked_at.is_(None),
        )
        if keep_session_id is not None:
            stmt = stmt.where(AdminSessionORM.id != keep_session_id)
        stmt = stmt.values(revoked_at=revoked_at)
        await session.execute(stmt)
