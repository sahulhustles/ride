"""Password hashing and JWT issuing/verification (AD-1).

Token shapes:

* user  — ``{"type": "user", "sub": "<user_id>", "iat", "exp"}``
* guest — ``{"type": "guest", "sub": "<guest_id>", "room_id": "<room_id>",
             "role": "member", "iat", "exp"}``

Guest tokens are additionally capped by the room's ``expires_at`` in ``AuthService``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import Settings

TokenKind = Literal["user", "guest"]

_password_hasher = PasswordHasher()


class TokenError(Exception):
    """Base class for token failures."""


class InvalidTokenError(TokenError):
    """Token is malformed, unsigned, or carries an unknown type."""


class ExpiredTokenError(TokenError):
    """Token is well formed but past its expiry."""


@dataclass(frozen=True, slots=True)
class TokenPayload:
    """Verified token claims."""

    subject: UUID
    kind: TokenKind
    room_id: UUID | None = None
    role: str | None = None


def hash_password(password: str) -> str:
    """Hash a plaintext password with argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Constant-time password verification; never raises on mismatch."""
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def _encode(claims: dict[str, Any], settings: Settings, expires_delta: timedelta) -> str:
    now = datetime.now(UTC)
    payload = {**claims, "iat": now, "exp": now + expires_delta}
    return jwt.encode(
        payload,
        settings.jwt_secret.get_secret_value(),
        algorithm=settings.jwt_algorithm,
    )


def create_user_token(
    user_id: UUID,
    *,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> str:
    """Issue an organizer token."""
    delta = expires_delta or timedelta(minutes=settings.access_token_expire_minutes)
    return _encode({"sub": str(user_id), "type": "user"}, settings, delta)


def create_guest_token(
    *,
    guest_id: UUID,
    room_id: UUID,
    role: str,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> str:
    """Issue a room-scoped guest token."""
    delta = expires_delta or timedelta(minutes=settings.guest_token_expire_minutes)
    return _encode(
        {
            "sub": str(guest_id),
            "type": "guest",
            "room_id": str(room_id),
            "role": role,
        },
        settings,
        delta,
    )


def decode_token(token: str, settings: Settings) -> TokenPayload:
    """Verify signature/expiry and return typed claims."""
    try:
        raw = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub", "type"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise ExpiredTokenError("token has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise InvalidTokenError("token is invalid") from exc

    kind = raw.get("type")
    if kind not in {"user", "guest"}:
        raise InvalidTokenError("token type is invalid")

    try:
        subject = UUID(str(raw["sub"]))
    except (KeyError, ValueError) as exc:
        raise InvalidTokenError("token subject is invalid") from exc

    room_id: UUID | None = None
    if kind == "guest":
        try:
            room_id = UUID(str(raw["room_id"]))
        except (KeyError, ValueError) as exc:
            raise InvalidTokenError("guest token is missing its room") from exc

    role = raw.get("role")
    return TokenPayload(
        subject=subject,
        kind=kind,
        room_id=room_id,
        role=role if isinstance(role, str) else None,
    )
