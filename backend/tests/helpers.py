"""Shared constants for tests."""

from __future__ import annotations

from datetime import datetime

ORGANIZER_EMAIL = "organizer@example.com"
ORGANIZER_PASSWORD = "correct-horse-battery-staple"
ORGANIZER_NAME = "Organizer"


def parse_dt(value: str) -> datetime:
    """Parse an API timestamp into an aware datetime."""
    return datetime.fromisoformat(value)
