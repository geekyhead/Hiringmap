"""Test fixtures.

Tests run against a real Postgres with PostGIS -- there is no sqlite fallback,
because geography columns, GIST indexes and native enums are the parts most
worth testing. Start the stack with ``make up`` first.

Each test gets a transaction that is rolled back afterwards, so tests never see
each other's writes and the schema is migrated exactly once per session.
"""

from __future__ import annotations

import asyncio
import os
import pathlib
from collections.abc import AsyncIterator, Iterator
from urllib.parse import urlsplit, urlunsplit

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, async_sessionmaker

from hiringmap.config import get_settings
from hiringmap.db import create_engine

API_ROOT = pathlib.Path(__file__).resolve().parents[1]


def _swap_database(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(path=f"/{database}"))


async def _recreate_database(admin_url: str, database: str) -> None:
    """Drop and recreate a scratch database. CREATE DATABASE cannot run inside
    a transaction, hence AUTOCOMMIT."""
    engine = create_engine(url=admin_url).execution_options(isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            await conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
            await conn.exec_driver_sql(f'CREATE DATABASE "{database}"')
    finally:
        await engine.dispose()


def _alembic_config(url: str) -> Config:
    config = Config(str(API_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(API_ROOT / "alembic"))
    config.attributes["configure_logger"] = False
    os.environ["DATABASE_URL"] = url
    return config


def migrate(url: str, revision: str = "head") -> None:
    """Run migrations against ``url``. Synchronous: env.py owns its own loop."""
    command.upgrade(_alembic_config(url), revision)


def downgrade(url: str, revision: str) -> None:
    command.downgrade(_alembic_config(url), revision)


def provision_database(database: str) -> str:
    """Create ``database`` from scratch and migrate it to head. Returns its URL."""
    settings = get_settings()
    admin_url = _swap_database(settings.database_url, "postgres")
    target_url = _swap_database(settings.database_url, database)
    asyncio.run(_recreate_database(admin_url, database))
    migrate(target_url)
    return target_url


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    original = os.environ.get("DATABASE_URL")
    url = provision_database("hiringmap_test")
    yield url
    if original is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = original


@pytest.fixture(scope="session")
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:
    engine = create_engine(url=database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def connection(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """An open connection inside a transaction that is always rolled back."""
    async with engine.connect() as conn:
        transaction = await conn.begin()
        try:
            yield conn
        finally:
            await transaction.rollback()


@pytest.fixture
async def session(connection: AsyncConnection) -> AsyncIterator[AsyncSession]:
    """A session bound to the rolled-back connection.

    ``join_transaction_mode="create_savepoint"`` lets application code call
    ``session.commit()`` normally -- it commits to a savepoint, and the outer
    transaction still rolls the whole thing back at teardown.
    """
    factory = async_sessionmaker(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    async with factory() as sess:
        yield sess


#: Redis database reserved for tests. The map caches responses by bbox and
#: filters, so without isolation one test's pins are served to the next -- and
#: flushing db 0 would wipe the developer's own cache.
TEST_REDIS_DB = 15


@pytest.fixture
async def client(connection: AsyncConnection) -> AsyncIterator[AsyncClient]:
    """An HTTP client against the app, wired to the test transaction."""
    from redis.asyncio import Redis

    from hiringmap.main import create_app

    settings = get_settings()
    redis = Redis.from_url(
        settings.redis_url.rsplit("/", 1)[0] + f"/{TEST_REDIS_DB}", decode_responses=True
    )
    await redis.flushdb()

    app = create_app()
    app.state.engine = connection.engine
    app.state.session_factory = async_sessionmaker(
        bind=connection,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    app.state.redis = redis

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client
    await redis.aclose()
