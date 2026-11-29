"""Unit tests for settings validation (no HTTP)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_defaults_are_local_friendly() -> None:
    settings = Settings(_env_file=None)

    assert settings.environment in {"local", "test"}
    assert settings.api_v1_prefix == "/api/v1"
    assert settings.room_default_ttl_hours == 24
    assert settings.member_stale_after_seconds == 120


def test_production_rejects_placeholder_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(_env_file=None, environment="production")


def test_blank_google_maps_key_becomes_none() -> None:
    settings = Settings(_env_file=None, google_maps_api_key="")

    assert settings.google_maps_api_key is None


def test_jwt_secret_is_masked_in_repr() -> None:
    secret = "s" * 48
    settings = Settings(_env_file=None, jwt_secret=secret)

    assert secret not in repr(settings)
