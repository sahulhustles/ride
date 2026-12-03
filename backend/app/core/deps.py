"""Shared FastAPI dependencies.

Resources (engine, session factory, Redis client) are created once in ``create_app`` and
stored on ``app.state``; these dependencies expose them without endpoints ever opening
connections themselves.

Authentication dependencies resolve the unified ``Principal`` (AD-1): a user JWT becomes
a ``UserPrincipal``; a guest JWT is re-validated against its room and member row so that
closed/expired rooms and revoked guests stop working immediately.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Annotated, cast

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.principal import GuestPrincipal, Principal, UserPrincipal
from app.core.security import ExpiredTokenError, InvalidTokenError, decode_token
from app.core.time import utcnow
from app.domain.alerts import NotificationDispatcher
from app.realtime.pubsub import PubSubManager
from app.repositories.member import MemberRepository
from app.repositories.room import RoomRepository
from app.repositories.user import UserRepository

bearer_scheme = HTTPBearer(
    auto_error=False,
    description="JWT issued by /auth/login, /auth/register, or /rooms/{code}/join",
)


def get_engine(request: Request) -> AsyncEngine:
    """Return the application's async engine."""
    return cast(AsyncEngine, request.app.state.engine)


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """Return the application's async session factory."""
    return cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)


def get_redis(request: Request) -> Redis:
    """Return the application's Redis client."""
    return cast(Redis, request.app.state.redis)


def get_app_settings(request: Request) -> Settings:
    """Return the application's settings."""
    return cast(Settings, request.app.state.settings)


def get_pubsub(request: Request) -> PubSubManager:
    """Return the application's room pub/sub manager."""
    return cast(PubSubManager, request.app.state.pubsub)


def get_alert_dispatcher(request: Request) -> NotificationDispatcher:
    """Return the configured alert dispatcher (logging or logging+FCM)."""
    return cast(NotificationDispatcher, request.app.state.alert_dispatcher)


async def get_db(
    factory: Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)],
) -> AsyncIterator[AsyncSession]:
    """Yield a request-scoped database session.

    Services own transaction boundaries and call ``commit()``; anything left
    uncommitted is rolled back when the session closes.
    """
    async with factory() as session:
        yield session


EngineDep = Annotated[AsyncEngine, Depends(get_engine)]
DbSessionDep = Annotated[AsyncSession, Depends(get_db)]
RedisDep = Annotated[Redis, Depends(get_redis)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
PubSubDep = Annotated[PubSubManager, Depends(get_pubsub)]
AlertDispatcherDep = Annotated[NotificationDispatcher, Depends(get_alert_dispatcher)]


async def get_current_principal(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session: DbSessionDep,
    settings: SettingsDep,
) -> Principal:
    """Resolve the caller from the ``Authorization: Bearer`` header."""
    if credentials is None:
        raise UnauthorizedError("authentication required", code="missing_token")
    if credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("unsupported authentication scheme", code="invalid_token")

    try:
        payload = decode_token(credentials.credentials, settings)
    except ExpiredTokenError as exc:
        raise UnauthorizedError("token has expired", code="token_expired") from exc
    except InvalidTokenError as exc:
        raise UnauthorizedError(str(exc), code="invalid_token") from exc

    if payload.kind == "user":
        user = await UserRepository(session).get_by_id(payload.subject)
        if user is None:
            raise UnauthorizedError("account no longer exists", code="invalid_token")
        return UserPrincipal(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
        )

    if payload.room_id is None:
        raise UnauthorizedError("guest token is missing its room", code="invalid_token")

    member = await MemberRepository(session).get_by_room_and_guest(payload.room_id, payload.subject)
    if member is None or member.guest_id is None:
        raise UnauthorizedError("guest session is no longer valid", code="invalid_token")

    room = await RoomRepository(session).get_by_id(payload.room_id)
    if room is None:
        raise UnauthorizedError("guest session is no longer valid", code="invalid_token")
    if room.closed_at is not None:
        raise ForbiddenError("room is closed", code="room_closed")
    if room.expires_at <= utcnow():
        raise ForbiddenError("room has expired", code="room_expired")

    return GuestPrincipal(
        member_id=member.id,
        guest_id=member.guest_id,
        room_id=payload.room_id,
        display_name=member.display_name,
        role=member.role,
    )


PrincipalDep = Annotated[Principal, Depends(get_current_principal)]


def get_current_user(principal: PrincipalDep) -> UserPrincipal:
    """Require a registered organizer account."""
    if not isinstance(principal, UserPrincipal):
        raise ForbiddenError("an organizer account is required", code="user_required")
    return principal


UserPrincipalDep = Annotated[UserPrincipal, Depends(get_current_user)]
