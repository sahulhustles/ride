"""Shared domain constants (kept free of ORM/FastAPI imports)."""

from __future__ import annotations

from typing import Final, Literal

StatusType = Literal["stuck", "wait", "coffee", "restroom"]

STATUS_TYPES: Final[tuple[StatusType, ...]] = ("stuck", "wait", "coffee", "restroom")

MotionState = Literal["still", "in_vehicle", "moving", "unknown"]

MOTION_STATES: Final[tuple[MotionState, ...]] = ("still", "in_vehicle", "moving", "unknown")

# A room always has exactly one organizer member; everyone else joins as a member.
# Phase 4 adds the leader/sweeper roles, which is why this is not a DB check constraint.
Role = Literal["organizer", "leader", "sweeper", "member"]

ROLE_ORGANIZER: Final[Role] = "organizer"
ROLE_LEADER: Final[Role] = "leader"
ROLE_SWEEPER: Final[Role] = "sweeper"
ROLE_MEMBER: Final[Role] = "member"

ROLES: Final[tuple[Role, ...]] = (ROLE_ORGANIZER, ROLE_LEADER, ROLE_SWEEPER, ROLE_MEMBER)

# Roles the organizer may hand out through the API (the organizer role itself is
# reserved for the room creator).
ASSIGNABLE_ROLES: Final[tuple[Role, ...]] = (ROLE_LEADER, ROLE_SWEEPER, ROLE_MEMBER)

AlertType = Literal["idle"]
ALERT_IDLE: Final[AlertType] = "idle"

Platform = Literal["android", "ios", "web"]

PLATFORMS: Final[tuple[Platform, ...]] = ("android", "ios", "web")
