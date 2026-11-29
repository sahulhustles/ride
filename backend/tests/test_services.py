"""Service-level tests: token refresh/verify without HTTP."""

from __future__ import annotations

from typing import Any

import pytest

from app.core.config import Settings
from app.core.errors import UnauthorizedError
from app.services.auth import AuthService


async def test_refresh_reissues_a_verifiable_user_token(
    organizer: dict[str, Any],
    db_session: Any,
    settings: Settings,
) -> None:
    service = AuthService(db_session, settings)

    refreshed = await service.refresh(organizer["access_token"])
    payload = service.verify_token(refreshed.access_token)

    assert refreshed.principal.type == "user"
    assert payload.kind == "user"
    assert str(payload.subject) == organizer["principal"]["id"]
    assert refreshed.expires_in == settings.access_token_expire_minutes * 60


async def test_refresh_rejects_guest_tokens(
    guest: dict[str, Any],
    db_session: Any,
    settings: Settings,
) -> None:
    service = AuthService(db_session, settings)

    with pytest.raises(UnauthorizedError) as excinfo:
        await service.refresh(guest["access_token"])

    assert excinfo.value.code == "invalid_token"
