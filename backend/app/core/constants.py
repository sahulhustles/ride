"""Shared domain constants (kept free of ORM/FastAPI imports)."""

from __future__ import annotations

from typing import Final, Literal

StatusType = Literal["stuck", "wait", "coffee", "restroom"]

STATUS_TYPES: Final[tuple[StatusType, ...]] = ("stuck", "wait", "coffee", "restroom")

# A room always has exactly one organizer member; everyone else joins as a member.
# Phase 4 adds the leader/sweeper roles, which is why this is not a DB check constraint.
Role = Literal["organizer", "member"]

ROLE_ORGANIZER: Final[Role] = "organizer"
ROLE_MEMBER: Final[Role] = "member"

ROLES: Final[tuple[Role, ...]] = (ROLE_ORGANIZER, ROLE_MEMBER)
