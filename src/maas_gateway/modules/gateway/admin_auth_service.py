"""Business logic for admin console login, session validation, logout, and password rotation."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maas_gateway.core.clock import Clock
from maas_gateway.core.errors import AuthenticationError, InvalidRequestError
from maas_gateway.core.logging import get_logger
from maas_gateway.core.security import (
    generate_admin_session_token,
    hash_password,
    hash_virtual_key,
    verify_password,
)
from maas_gateway.modules.gateway.admin_auth_repository import AdminAuthRepository
from maas_gateway.modules.gateway.admin_auth_schemas import (
    AdminChangePasswordRequest,
    AdminLoginRequest,
    AdminLoginResponse,
    AdminUserResponse,
)
from maas_gateway.modules.gateway.models import AdminSessionORM, AdminUserORM

_logger = get_logger("maas_gateway.admin_auth")


@dataclass(frozen=True, slots=True)
class AdminPrincipal:
    """Authenticated control-plane caller attached to request.state."""

    auth_type: str  # "session" | "master_token"
    user_id: str
    username: str
    display_name: str
    role: str
    session_id: str | None = None


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize naive datetimes returned by SQLite to UTC-aware datetimes."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _to_user_response(user: AdminUserORM) -> AdminUserResponse:
    return AdminUserResponse(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        status=user.status,
        last_login_at=_ensure_utc(user.last_login_at) if user.last_login_at else None,
        created_at=_ensure_utc(user.created_at),
    )


class AdminAuthService:
    """Manages control-plane administrator accounts and revocable short-lived sessions."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        clock: Clock,
        token_hash_salt: str,
        *,
        session_ttl_seconds: int = 28800,
        short_session_ttl_seconds: int = 7200,
    ) -> None:
        self._session_factory = session_factory
        self._clock = clock
        self._token_hash_salt = token_hash_salt
        self._session_ttl_seconds = session_ttl_seconds
        self._short_session_ttl_seconds = short_session_ttl_seconds
        self._repo = AdminAuthRepository()

    async def ensure_bootstrap_admin(
        self,
        username: str,
        password: str,
        display_name: str,
    ) -> bool:
        """Seed the initial super_admin account if and only if admin_users is empty."""
        clean_username = username.strip()
        if not clean_username or not password:
            return False

        async with self._session_factory() as db:
            if await self._repo.count_users(db) > 0:
                return False
            now = self._clock.now()
            user = AdminUserORM(
                id=f"adm_{uuid4().hex[:24]}",
                username=clean_username,
                display_name=display_name.strip() or clean_username,
                password_hash=hash_password(password),
                role="super_admin",
                status="active",
                last_login_at=None,
                created_at=now,
                updated_at=now,
            )
            await self._repo.create_user(db, user)
            await db.commit()
            _logger.info(
                "admin_bootstrap_seeded",
                admin_user_id=user.id,
                username=user.username,
                role=user.role,
            )
            return True

    async def login(
        self,
        payload: AdminLoginRequest,
        *,
        client_ip: str | None = None,
        user_agent: str | None = None,
    ) -> AdminLoginResponse:
        """Authenticate username/password and issue a short-lived opaque session token."""
        username = payload.username.strip()
        async with self._session_factory() as db:
            user = await self._repo.get_user_by_username(db, username)
            if user is None or not verify_password(payload.password, user.password_hash):
                _logger.warning(
                    "admin_login_failed",
                    username=username,
                    client_ip=client_ip,
                    reason="invalid_credentials",
                )
                raise AuthenticationError(
                    "Invalid username or password",
                    code="invalid_credentials",
                )

            if user.status != "active":
                _logger.warning(
                    "admin_login_failed",
                    username=username,
                    admin_user_id=user.id,
                    client_ip=client_ip,
                    reason="account_disabled",
                )
                raise AuthenticationError(
                    "Administrator account is disabled",
                    code="admin_account_disabled",
                )

            now = self._clock.now()
            ttl = (
                self._session_ttl_seconds
                if payload.remember_me
                else self._short_session_ttl_seconds
            )
            expires_at = now + timedelta(seconds=ttl)
            plaintext_token = generate_admin_session_token()
            token_hash = hash_virtual_key(plaintext_token, self._token_hash_salt)

            admin_session = AdminSessionORM(
                id=f"ses_{uuid4().hex[:24]}",
                admin_user_id=user.id,
                token_hash=token_hash,
                expires_at=expires_at,
                revoked_at=None,
                client_ip=client_ip[:64] if client_ip else None,
                user_agent=user_agent[:256] if user_agent else None,
                created_at=now,
            )
            user.last_login_at = now
            user.updated_at = now
            await self._repo.create_session(db, admin_session)
            await db.commit()

            _logger.info(
                "admin_login_succeeded",
                admin_user_id=user.id,
                username=user.username,
                session_id=admin_session.id,
                client_ip=client_ip,
                expires_in=ttl,
            )
            return AdminLoginResponse(
                access_token=plaintext_token,
                expires_at=expires_at,
                expires_in=ttl,
                user=_to_user_response(user),
            )

    async def authenticate_session(
        self,
        plaintext_token: str,
        *,
        error_code: str = "invalid_admin_token",
    ) -> AdminPrincipal:
        """Validate an adm-maas-* session token against DB hash, revocation, and expiry."""
        token_hash = hash_virtual_key(plaintext_token, self._token_hash_salt)
        async with self._session_factory() as db:
            pair = await self._repo.get_session_with_user_by_token_hash(db, token_hash)
            if pair is None:
                raise AuthenticationError("Invalid or expired admin session", code=error_code)

            admin_session, user = pair
            if admin_session.revoked_at is not None:
                raise AuthenticationError("Admin session has been revoked", code=error_code)

            now = self._clock.now()
            if _ensure_utc(admin_session.expires_at) <= now:
                raise AuthenticationError("Admin session has expired", code=error_code)

            if user.status != "active":
                raise AuthenticationError("Administrator account is disabled", code=error_code)

            return AdminPrincipal(
                auth_type="session",
                user_id=user.id,
                username=user.username,
                display_name=user.display_name,
                role=user.role,
                session_id=admin_session.id,
            )

    async def logout(self, principal: AdminPrincipal) -> None:
        """Revoke the active admin session (no-op for static master token)."""
        if principal.session_id is None:
            return
        async with self._session_factory() as db:
            await self._repo.revoke_session_by_id(db, principal.session_id, self._clock.now())
            await db.commit()
        _logger.info(
            "admin_logout",
            admin_user_id=principal.user_id,
            username=principal.username,
            session_id=principal.session_id,
        )

    async def get_profile(self, principal: AdminPrincipal) -> AdminUserResponse:
        """Return sanitized profile for the authenticated admin principal."""
        if principal.auth_type == "master_token":
            now = self._clock.now()
            return AdminUserResponse(
                id=principal.user_id,
                username=principal.username,
                display_name=principal.display_name,
                role=principal.role,
                status="active",
                last_login_at=None,
                created_at=now,
            )

        async with self._session_factory() as db:
            user = await self._repo.get_user_by_id(db, principal.user_id)
            if user is None:
                raise AuthenticationError("Admin user not found", code="invalid_admin_token")
            return _to_user_response(user)

    async def change_password(
        self,
        principal: AdminPrincipal,
        payload: AdminChangePasswordRequest,
    ) -> None:
        """Verify current password, rotate scrypt hash, and revoke other active sessions."""
        if principal.auth_type != "session":
            raise InvalidRequestError(
                "Password change requires an admin user session",
                code="session_required",
            )

        async with self._session_factory() as db:
            user = await self._repo.get_user_by_id(db, principal.user_id)
            if user is None or not verify_password(payload.current_password, user.password_hash):
                raise AuthenticationError(
                    "Current password is incorrect",
                    code="invalid_credentials",
                )

            now = self._clock.now()
            user.password_hash = hash_password(payload.new_password)
            user.updated_at = now
            await self._repo.revoke_other_sessions(
                db,
                admin_user_id=user.id,
                keep_session_id=principal.session_id,
                revoked_at=now,
            )
            await db.commit()

        _logger.info(
            "admin_password_changed",
            admin_user_id=principal.user_id,
            username=principal.username,
        )
