"""SQLAlchemy models.

Importing this package registers every model on ``Base.metadata`` (used by Alembic).
"""

from __future__ import annotations

from app.models.alert import Alert
from app.models.device_token import DeviceToken
from app.models.location_sample import LocationSample
from app.models.member import Member
from app.models.room import Room
from app.models.route import Route
from app.models.status_event import StatusEvent
from app.models.user import User

__all__ = [
    "Alert",
    "DeviceToken",
    "LocationSample",
    "Member",
    "Room",
    "Route",
    "StatusEvent",
    "User",
]
