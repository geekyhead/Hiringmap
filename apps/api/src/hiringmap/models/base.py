"""Declarative base, naming conventions, and the PostgreSQL enum bridge."""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Deterministic constraint and index names. Without this, Alembic autogenerate
# invents names that differ between the models and what Postgres reflects, and
# the "no drift" test in tests/test_migrations.py becomes noise.
NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = sa.MetaData(naming_convention=NAMING_CONVENTION)


def pg_enum_name(enum_cls: type[StrEnum]) -> str:
    """The PostgreSQL type name declared on an enum via ``__pg_name__``."""
    name = getattr(enum_cls, "__pg_name__", None)
    if not isinstance(name, str) or not name:
        raise TypeError(f"{enum_cls.__name__} is missing a __pg_name__ declaration")
    return name


def pg_enum(enum_cls: type[StrEnum], **kwargs: Any) -> postgresql.ENUM:
    """A column type bound to an existing PostgreSQL enum type.

    ``create_type=False`` because the baseline migration owns type creation.
    ``values_callable`` makes Postgres store the enum *values* rather than the
    Python member names, so the database reads the same as the API.
    """
    return postgresql.ENUM(
        enum_cls,
        name=pg_enum_name(enum_cls),
        values_callable=lambda enum: [member.value for member in enum],
        create_type=False,
        **kwargs,
    )


class TimestampMixin:
    """``created_at`` set by the database; ``updated_at`` maintained by the ORM.

    The ingestion pipeline writes with bulk upserts that bypass the ORM, so it
    sets ``updated_at`` explicitly in the statement. Deliberately no trigger:
    one fewer piece of invisible database behaviour to reason about.
    """

    created_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
        nullable=False,
    )
