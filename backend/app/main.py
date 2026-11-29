"""Application factory for the Convoy API.

Resources are created eagerly in ``create_app`` (engine and Redis client construction
is lazy — no I/O), so tests can drive the app through ``ASGITransport`` without running
the lifespan. The lifespan owns startup logging and shutdown disposal.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.db.session import create_engine, create_session_factory

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "starting %s v%s [%s]",
            settings.app_name,
            settings.app_version,
            settings.environment,
        )
        try:
            yield
        finally:
            await app.state.redis.aclose()
            await app.state.engine.dispose()
            logger.info("shutdown complete")

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Real-time group-travel backend: ephemeral rooms, live locations, "
            "awareness alerts, and a resilience layer for dead zones."
        ),
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    application.state.settings = settings
    application.state.engine = create_engine(settings)
    application.state.session_factory = create_session_factory(application.state.engine)
    application.state.redis = Redis.from_url(settings.redis_url, decode_responses=True)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allow_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    register_exception_handlers(application)
    application.include_router(api_router, prefix=settings.api_v1_prefix)
    return application


app = create_app()
