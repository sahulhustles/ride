"""Authentication: organizer accounts and room-scoped guest tokens (AD-1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import ConflictError, UnauthorizedError
from app.core.principal import Principal, UserPrincipal
from app.core.security import (
    TokenPayload,
    create_guest_token,
    create_user_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.core.time import utcnow
from app.models.member import Member
from app.models.room import Room
from app.models.user import User
from app.repositories.user import UserRepository
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from app.schemas.principal import PrincipalResponse

# Verified against when an email is unknown, so login timing does not reveal accounts.
_DUMMY_PASSWORD_HASH = (
    "$argon2id$v=19$m=65536,t=3,p=4$+VJV7b09SHkiH5z9EDsnXg"
    "$LUP39BY4Ez9giHpR7mYHby/WgIUlR/AkOAOkcHUfS70"
)


@dataclass(frozen=True, slots=True)
class IssuedToken:
    """A signed JWT and its lifetime in seconds."""

    access_token: str
    expires_in: int


class AuthService:
    """Registration, login, token issuing and verification."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._users = UserRepository(session)

    async def register(self, payload: RegisterRequest) -> TokenResponse:
        """Create an organizer account and return a user token."""
        if await self._users.get_by_email(payload.email) is not None:
            raise ConflictError("email is already registered", code="email_taken")

        user = await self._users.create(
            email=payload.email,
            password_hash=hash_password(payload.password),
            display_name=payload.display_name,
        )
        await self._session.commit()

        return self._token_response(self._principal_for(user), self.issue_user_token(user))

    async def login(self, payload: LoginRequest) -> TokenResponse:
        """Verify credentials and return a user token."""
        user = await self._users.get_by_email(payload.email)
        if user is None:
            verify_password(payload.password, _DUMMY_PASSWORD_HASH)
            raise UnauthorizedError("invalid email or password", code="invalid_credentials")

        if not verify_password(payload.password, user.password_hash):
            raise UnauthorizedError("invalid email or password", code="invalid_credentials")

        return self._token_response(self._principal_for(user), self.issue_user_token(user))

    def issue_user_token(self, user: User) -> IssuedToken:
        """Issue an organizer JWT."""
        return IssuedToken(
            access_token=create_user_token(user.id, settings=self._settings),
            expires_in=self._settings.access_token_expire_minutes * 60,
        )

    def issue_guest_token(self, member: Member, room: Room) -> IssuedToken:
        """Issue a guest JWT scoped to the member's room, capped by room expiry."""
        if member.guest_id is None:
            raise ValueError("guest member has no guest_id")

        lifetime = timedelta(minutes=self._settings.guest_token_expire_minutes)
        remaining = room.expires_at - utcnow()
        if remaining < lifetime:
            lifetime = max(remaining, timedelta(seconds=1))

        token = create_guest_token(
            guest_id=member.guest_id,
            room_id=member.room_id,
            role=member.role,
            settings=self._settings,
            expires_delta=lifetime,
        )
        return IssuedToken(access_token=token, expires_in=int(lifetime.total_seconds()))

    def verify_token(self, token: str) -> TokenPayload:
        """Verify a token's signature and expiry and return its claims."""
        return decode_token(token, self._settings)

    async def refresh(self, token: str) -> TokenResponse:
        """Re-issue a user token from a still-valid organizer token."""
        payload = self.verify_token(token)
        if payload.kind != "user":
            raise UnauthorizedError("only organizer tokens can be refreshed", code="invalid_token")

        user = await self._users.get_by_id(payload.subject)
        if user is None:
            raise UnauthorizedError("account no longer exists", code="invalid_token")

        return self._token_response(self._principal_for(user), self.issue_user_token(user))

    @staticmethod
    def _principal_for(user: User) -> UserPrincipal:
        return UserPrincipal(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
        )

    @staticmethod
    def _token_response(principal: Principal, issued: IssuedToken) -> TokenResponse:
        return TokenResponse(
            access_token=issued.access_token,
            expires_in=issued.expires_in,
            principal=PrincipalResponse.from_principal(principal),
        )
