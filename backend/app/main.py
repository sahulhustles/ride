"""Application factory for the Convoy API.

Resources are created eagerly in ``create_app`` (engine and Redis client construction
is lazy — no I/O), so tests can drive the app through ``ASGITransport`` without running
the lifespan. The lifespan owns startup logging and shutdown disposal.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.v1.router import api_router
from app.core.config import Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.db.session import create_engine, create_session_factory
from app.realtime.connection_manager import connection_manager
from app.realtime.pubsub import PubSubManager
from app.services.notifications import build_dispatcher
from app.tasks.room_expiry import room_expiry_loop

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
        await app.state.pubsub.start()
        expiry_task = asyncio.create_task(room_expiry_loop(app))
        try:
            yield
        finally:
            expiry_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await expiry_task
            await app.state.pubsub.stop()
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
    application.state.pubsub = PubSubManager(application.state.redis, connection_manager)
    application.state.alert_dispatcher = build_dispatcher(
        settings,
        application.state.session_factory,
        connection_manager,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allow_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

    @application.middleware("http")
    async def add_security_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        """Baseline browser security headers (AD-10)."""
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if settings.environment != "local":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

    register_exception_handlers(application)
    application.include_router(api_router, prefix=settings.api_v1_prefix)
    return application


app = create_app()
