"""Logging configuration (stdlib only, per AGENTS.md)."""

from __future__ import annotations

import logging

_LOG_FORMAT = "%(asctime)s %(levelname)-8s %(name)s %(message)s"
_DATE_FORMAT = "%Y-%m-%dT%H:%M:%S%z"


def configure_logging(level: str) -> None:
    """Configure root logging once, with a consistent format for app and uvicorn."""
    logging.basicConfig(
        level=level.upper(),
        format=_LOG_FORMAT,
        datefmt=_DATE_FORMAT,
        force=True,
    )
    for noisy in ("uvicorn.access",):
        logging.getLogger(noisy).setLevel(level.upper())
