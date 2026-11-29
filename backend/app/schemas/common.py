"""Shared constrained string types for request validation."""

from __future__ import annotations

from typing import Annotated

from pydantic import StringConstraints

# Pragmatic email validation without pulling in an extra dependency.
EmailAddress = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        min_length=3,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    ),
]

DisplayName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=80),
]

RoomTitle = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120),
]

Password = Annotated[str, StringConstraints(min_length=8, max_length=128)]
