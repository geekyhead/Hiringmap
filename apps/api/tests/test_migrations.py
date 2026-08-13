"""The migrations and the models must describe the same database."""

from __future__ import annotations

import asyncio
import os

import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from hiringmap.db import create_engine
from hiringmap.models import Base
from hiringmap.schema_compare import include_object
from tests.conftest import downgrade, migrate, provision_database

#: Every table the baseline migration owns. `alembic_version` is excluded --
#: it survives a downgrade to base by design.
OUR_TABLES = frozenset(Base.metadata.tables)


def _diff(sync_connection: Connection) -> list[object]:
    context = MigrationContext.configure(
        sync_connection,
        opts={
            "include_object": include_object,
            "compare_type": True,
            "compare_server_default": False,
            "target_metadata": Base.metadata,
        },
    )
    return list(compare_metadata(context, Base.metadata))


async def test_models_match_migrations(engine: AsyncEngine) -> None:
    """Autogenerate against a migrated database must find nothing to do.

    This is the whole safety net for hand-written migrations: if someone edits
    a model without writing a migration, or writes one that does not match,
    this fails.
    """
    async with engine.connect() as conn:
        diff = await conn.run_sync(_diff)

    assert diff == [], (
        "Models and migrations disagree. Either write a migration "
        '(`make revision m="..."`) or fix the model.\n'
        f"Differences: {diff}"
    )


async def test_extensions_installed(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        rows = await conn.execute(sa.text("SELECT extname FROM pg_extension ORDER BY extname"))
        installed = {row[0] for row in rows}
    assert {"postgis", "pg_trgm"} <= installed


async def test_expression_indexes_exist(engine: AsyncEngine) -> None:
    """The indexes deliberately hidden from autogenerate still have to be real."""
    async with engine.connect() as conn:
        rows = await conn.execute(
            sa.text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public'")
        )
        indexes = {row[0] for row in rows}

    assert "ix_companies_name_trgm" in indexes
    assert "ix_jobs_title_trgm" in indexes
    assert "uq_job_sources_job_id_source_source_job_id" in indexes
    assert "ix_company_locations_geom" in indexes


async def test_geom_index_is_gist(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        definition = (
            await conn.execute(
                sa.text(
                    "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_company_locations_geom'"
                )
            )
        ).scalar_one()
    assert "USING gist" in definition


async def _public_tables(url: str) -> set[str]:
    engine = create_engine(url=url)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                sa.text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
            return {row[0] for row in rows}
    finally:
        await engine.dispose()


def test_downgrade_then_upgrade_is_clean() -> None:
    """A migration that cannot be rolled back is not finished.

    Runs on its own database so a failure here cannot corrupt the main test one.
    Synchronous because Alembic's env.py owns its own event loop.
    """
    original = os.environ.get("DATABASE_URL")
    try:
        url = provision_database("hiringmap_test_downgrade")
        assert "jobs" in asyncio.run(_public_tables(url))

        downgrade(url, "base")
        after_downgrade = asyncio.run(_public_tables(url))
        assert OUR_TABLES.isdisjoint(after_downgrade), (
            f"downgrade left tables behind: {sorted(OUR_TABLES & after_downgrade)}"
        )

        migrate(url)
        assert asyncio.run(_public_tables(url)) >= OUR_TABLES
    finally:
        if original is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = original
