"""Alembic environment — async engine, settings-driven URL.

The database URL is never stored in ``alembic.ini``; it comes from
``app.core.config.Settings.database_url`` (env / ``.env``).
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig
from typing import Any

from alembic import context
from sqlalchemy import pool, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

from app import models  # noqa: F401  # registers models on Base.metadata
from app.core.config import get_settings
from app.db.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = get_settings()
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Emit SQL without a DBAPI connection (``alembic upgrade --sql``)."""
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def _extension_owned_tables(connection: Connection) -> set[str]:
    """Tables created by PostgreSQL extensions (PostGIS, tiger, topology).

    Autogenerate must never propose dropping them just because they are absent from
    our metadata (AD-4 keeps the PostGIS image from Phase 1).
    """
    rows = connection.execute(
        text(
            """
            SELECT c.relname
            FROM pg_depend d
            JOIN pg_class c ON c.oid = d.objid
            JOIN pg_extension e ON e.oid = d.refobjid
            WHERE d.classid = 'pg_class'::regclass
              AND d.refclassid = 'pg_extension'::regclass
              AND c.relkind IN ('r', 'p', 'v')
            """
        )
    )
    return {name for (name,) in rows}


def do_run_migrations(connection: Connection) -> None:
    """Run migrations on a synchronous proxy of the async connection."""
    extension_tables = _extension_owned_tables(connection)
    # The introspection query above autobegins a transaction. End it, otherwise
    # Alembic's begin_transaction() would create a SAVEPOINT and the migration would
    # be rolled back when the connection closes.
    connection.commit()

    def include_object(
        obj: Any,
        name: str | None,
        type_: str,
        reflected: bool,
        compare_to: Any,
    ) -> bool:
        return not (type_ == "table" and reflected and name in extension_tables)

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create an async engine and run migrations through it."""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
