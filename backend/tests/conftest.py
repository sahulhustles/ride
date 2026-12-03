"""Shared pytest fixtures: isolated test database, app instance and HTTP client.

The environment is configured *before* importing the app so settings and the engine
bind to the test database and a dedicated Redis logical database.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from typing import Any, cast

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    create_async_engine,
)
from starlette.testclient import TestClient

os.environ["ENVIRONMENT"] = "test"
os.environ.setdefault(
    "TEST_DATABASE_URL",
    "postgresql+asyncpg://convoy:convoy@127.0.0.1:5433/convoy_test",
)
os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6379/15")

from fastapi import FastAPI

from app.core.config import Settings, get_settings
from app.db.base import Base
from app.main import create_app
from tests.helpers import ORGANIZER_EMAIL, ORGANIZER_NAME, ORGANIZER_PASSWORD

TEST_DATABASE_URL = os.environ["TEST_DATABASE_URL"]

_APP_TABLES = (
    "users, rooms, members, status_events, location_samples, routes, alerts, device_tokens"
)

_GEOM_FUNCTION_SQL = """
CREATE OR REPLACE FUNCTION location_samples_sync_geom()
RETURNS trigger AS $$
BEGIN
    NEW.geom := ST_SetSRID(ST_MakePoint(NEW.longitude, NEW.latitude), 4326)::geography;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql
"""

_GEOM_TRIGGER_SQL = """
CREATE TRIGGER trg_location_samples_sync_geom
BEFORE INSERT OR UPDATE OF latitude, longitude ON location_samples
FOR EACH ROW EXECUTE FUNCTION location_samples_sync_geom()
"""


def _database_name(url: str) -> str:
    name = make_url(url).database
    if not name:
        raise RuntimeError(f"TEST_DATABASE_URL has no database name: {url!r}")
    return name


async def _ensure_database(url: str) -> None:
    """Create the test database if it does not exist yet."""
    name = _database_name(url)
    admin_engine = create_async_engine(
        make_url(url).set(database="postgres"),
        isolation_level="AUTOCOMMIT",
    )
    try:
        async with admin_engine.connect() as connection:
            exists = await connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": name},
            )
            if not exists:
                await connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        await admin_engine.dispose()


async def _create_schema(url: str) -> None:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            # The test database is created with ``create_all`` rather than Alembic,
            # so mirror the PostGIS extension and the geom sync trigger here.
            await connection.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
            await connection.run_sync(Base.metadata.drop_all)
            await connection.run_sync(Base.metadata.create_all)
            await connection.execute(text(_GEOM_FUNCTION_SQL))
            await connection.execute(text(_GEOM_TRIGGER_SQL))
    finally:
        await engine.dispose()


async def _drop_schema(url: str) -> None:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.drop_all)
    finally:
        await engine.dispose()


async def _truncate_tables(url: str) -> None:
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(f"TRUNCATE {_APP_TABLES} RESTART IDENTITY CASCADE"))
    finally:
        await engine.dispose()


@pytest.fixture(scope="session", autouse=True)
def database_schema() -> Iterator[None]:
    """Create the schema once per test session, then drop it."""

    async def setup() -> None:
        await _ensure_database(TEST_DATABASE_URL)
        await _create_schema(TEST_DATABASE_URL)

    async def teardown() -> None:
        await _drop_schema(TEST_DATABASE_URL)

    asyncio.run(setup())
    yield
    asyncio.run(teardown())


@pytest.fixture(autouse=True)
def clean_database(database_schema: None) -> Iterator[None]:
    """Start every test from empty tables."""
    asyncio.run(_truncate_tables(TEST_DATABASE_URL))
    yield


@pytest.fixture
def settings() -> Settings:
    """Fresh settings bound to the test environment."""
    get_settings.cache_clear()
    return get_settings()


@pytest_asyncio.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    """A configured application instance with resources disposed afterwards."""
    application = create_app(settings)
    try:
        yield application
    finally:
        await application.state.redis.aclose()
        await application.state.engine.dispose()


@pytest_asyncio.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """An httpx client talking to the app in-process."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client


@pytest_asyncio.fixture
async def db_session(app: FastAPI) -> AsyncIterator[AsyncSession]:
    """A database session for arranging test data directly."""
    async with app.state.session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def db_engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    """An engine bound to the pytest event loop for asserting persisted rows."""
    engine = create_async_engine(settings.database_url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def redis_client(settings: Settings) -> AsyncIterator[Redis]:
    """A Redis client bound to the pytest event loop."""
    client = Redis.from_url(settings.redis_url, decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()


@pytest_asyncio.fixture
async def ws_client(settings: Settings) -> AsyncIterator[Any]:
    """A ``TestClient`` whose lifespan owns the app's engine and Redis client.

    WebSocket tests need ``starlette.testclient.TestClient`` because httpx's
    ``ASGITransport`` does not implement ``websocket_connect``.
    """
    application = create_app(settings)
    with TestClient(application) as client:
        yield client


@pytest_asyncio.fixture
async def organizer(client: AsyncClient) -> dict[str, Any]:
    """A registered organizer, with its token response."""
    response = await client.post(
        "/api/v1/auth/register",
        json={
            "email": ORGANIZER_EMAIL,
            "password": ORGANIZER_PASSWORD,
            "display_name": ORGANIZER_NAME,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


@pytest.fixture
def auth_headers(organizer: dict[str, Any]) -> dict[str, str]:
    """Authorization header for the organizer."""
    return {"Authorization": f"Bearer {organizer['access_token']}"}


@pytest_asyncio.fixture
async def room(client: AsyncClient, auth_headers: dict[str, str]) -> dict[str, Any]:
    """A room owned by the organizer."""
    response = await client.post(
        "/api/v1/rooms",
        json={"title": "Sunday Ghats Ride"},
        headers=auth_headers,
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


@pytest_asyncio.fixture
async def guest(client: AsyncClient, room: dict[str, Any]) -> dict[str, Any]:
    """A guest who joined the organizer's room."""
    response = await client.post(
        f"/api/v1/rooms/{room['code']}/join",
        json={"display_name": "Guest Rider"},
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


@pytest.fixture
def guest_headers(guest: dict[str, Any]) -> dict[str, str]:
    """Authorization header for the guest."""
    return {"Authorization": f"Bearer {guest['access_token']}"}
