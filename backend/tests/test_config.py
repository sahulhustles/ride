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
    assert settings.fcm_enabled is False
    assert "testserver" in settings.allowed_hosts


def test_production_rejects_placeholder_jwt_secret() -> None:
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(_env_file=None, environment="production")


def test_production_requires_https_public_base_url() -> None:
    with pytest.raises(ValidationError, match="PUBLIC_BASE_URL"):
        Settings(
            _env_file=None,
            environment="production",
            jwt_secret="s" * 48,
            public_base_url="http://convoy.example.com",
        )


def test_production_accepts_https_public_base_url() -> None:
    settings = Settings(
        _env_file=None,
        environment="production",
        jwt_secret="s" * 48,
        public_base_url="https://convoy.example.com",
    )

    assert settings.invite_url("ABC12345") == "https://convoy.example.com/join/ABC12345"


def test_blank_fcm_credentials_become_none() -> None:
    settings = Settings(
        _env_file=None,
        fcm_enabled=True,
        fcm_service_account_json="",
        fcm_credentials_path="  ",
    )

    assert settings.fcm_service_account_json is None
    assert settings.fcm_credentials_path is None
    assert settings.fcm_credentials_configured is False


def test_blank_google_maps_key_becomes_none() -> None:
    settings = Settings(_env_file=None, google_maps_api_key="")

    assert settings.google_maps_api_key is None


def test_jwt_secret_is_masked_in_repr() -> None:
    secret = "s" * 48
    settings = Settings(_env_file=None, jwt_secret=secret)

    assert secret not in repr(settings)
