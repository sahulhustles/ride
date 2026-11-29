"""Authentication request/response models."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.schemas.common import DisplayName, EmailAddress, Password
from app.schemas.principal import PrincipalResponse


class RegisterRequest(BaseModel):
    """Organizer sign-up."""

    email: EmailAddress
    password: Password
    display_name: DisplayName


class LoginRequest(BaseModel):
    """Organizer login."""

    email: EmailAddress
    password: Password


class TokenResponse(BaseModel):
    """A freshly issued JWT plus the principal it represents."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    principal: PrincipalResponse
