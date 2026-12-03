"""Typed application settings.

Every environment-dependent value lives here (AGENTS.md: config only via
``core/config.py``). No other module reads ``os.environ``.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "staging", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]

# Clearly-labelled placeholder for local development and tests only. Staging and
# production refuse to start while this value is in place (see AD-1).
_LOCAL_JWT_SECRET = "local-development-only-jwt-secret-do-not-use-in-production"


class Settings(BaseSettings):
    """Runtime configuration, loaded from environment variables and ``.env``."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # --- Application ---
    app_name: str = "Convoy API"
    app_version: str = "0.1.0"
    environment: Environment = "local"
    debug: bool = False
    api_v1_prefix: str = "/api/v1"
    log_level: LogLevel = "INFO"

    # --- Database (PostGIS image from Phase 1; plain columns until Phase 4, AD-4) ---
    database_url: str = "postgresql+asyncpg://convoy:convoy@127.0.0.1:5433/convoy"
    db_echo: bool = False
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)

    # --- Redis (Phase 3 fan-out / presence) ---
    redis_url: str = "redis://127.0.0.1:6379/0"

    # --- Auth (AD-1: JWT for organizers and room-scoped guest tokens) ---
    jwt_secret: SecretStr = Field(default=SecretStr(_LOCAL_JWT_SECRET), min_length=32)
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_expire_minutes: int = Field(default=12 * 60, ge=1)
    guest_token_expire_minutes: int = Field(default=12 * 60, ge=1)

    # --- Rooms (AD-3: lifetime is TTL-driven, never socket presence) ---
    room_default_ttl_hours: int = Field(default=24, ge=1, le=24 * 14)
    room_expiry_scan_interval_seconds: int = Field(default=60, ge=5)
    member_stale_after_seconds: int = Field(default=120, ge=10)
    status_default_ttl_minutes: int = Field(default=15, ge=1, le=24 * 60)
    # Realtime layer: keep only the newest N GPS samples per member.
    location_history_limit: int = Field(default=100, ge=1, le=10_000)

    # --- Idle detection and alerts (Phase 4) ---
    idle_threshold_seconds: int = Field(default=300, ge=1)
    dwell_radius_meters: float = Field(default=50.0, gt=0)
    alert_dedupe_window_seconds: int = Field(default=600, ge=1)
    # Offline store-and-forward: cap one upload so a client cannot exhaust memory.
    location_batch_max_size: int = Field(default=500, ge=1, le=5_000)
    # GPX import guardrails.
    gpx_max_points: int = Field(default=10_000, ge=2)

    # --- Push notifications (Phase 5, AD-6/AD-7) ---
    # Disabled by default so local dev and tests need no Firebase credentials.
    fcm_enabled: bool = False
    fcm_project_id: str | None = None
    fcm_service_account_json: SecretStr | None = None
    fcm_credentials_path: str | None = None

    # --- Public URLs / production HTTP (Phase 5, AD-10) ---
    public_base_url: str = "http://127.0.0.1:8000"
    allowed_hosts: list[str] = Field(
        default_factory=lambda: ["localhost", "127.0.0.1", "testserver"]
    )

    # --- Maps (AD-2: Google Maps; keys come from env and are never committed) ---
    google_maps_api_key: SecretStr | None = None

    # --- HTTP ---
    cors_allow_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )

    @field_validator("google_maps_api_key", mode="before")
    @classmethod
    def _blank_maps_key_is_none(cls, value: object) -> object:
        """Treat ``GOOGLE_MAPS_API_KEY=`` as unset instead of an empty secret."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("fcm_service_account_json", "fcm_credentials_path", mode="before")
    @classmethod
    def _blank_optional_string_is_none(cls, value: object) -> object:
        """Treat empty FCM credential settings as unset."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _reject_local_secret_outside_local(self) -> Settings:
        """Fail fast if a deployment is still using the local placeholder secret."""
        if (
            self.environment in {"staging", "production"}
            and self.jwt_secret.get_secret_value() == _LOCAL_JWT_SECRET
        ):
            raise ValueError("JWT_SECRET must be set to a strong value outside local/test")
        return self

    @model_validator(mode="after")
    def _require_https_public_url_outside_local(self) -> Settings:
        """Public invite links must be HTTPS in staging/production (AD-10)."""
        if self.environment in {"staging", "production"} and not self.public_base_url.startswith(
            "https://"
        ):
            raise ValueError("PUBLIC_BASE_URL must use https:// outside local/test")
        return self

    @property
    def fcm_credentials_configured(self) -> bool:
        """True when either supported Firebase credential source is present."""
        return bool(self.fcm_service_account_json or self.fcm_credentials_path)

    def invite_url(self, code: str) -> str:
        """Build the public invite link for a room code."""
        return f"{self.public_base_url.rstrip('/')}/join/{code}"


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()
