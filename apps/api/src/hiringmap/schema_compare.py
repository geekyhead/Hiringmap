"""Shared autogenerate filtering.

Lives outside ``alembic/env.py`` because the drift test needs the same rules
and importing env.py would execute a migration run as a side effect.
"""

from __future__ import annotations

from typing import Any

from geoalchemy2 import alembic_helpers

from hiringmap.models import MIGRATION_OWNED_INDEXES

#: Tables and views PostGIS creates for itself in the public schema.
#: Autogenerate would cheerfully propose dropping them.
POSTGIS_OWNED = frozenset(
    {
        "spatial_ref_sys",
        "geography_columns",
        "geometry_columns",
        "raster_columns",
        "raster_overviews",
    }
)


def include_object(
    obj: Any,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: Any,
) -> bool:
    """Decide whether Alembic should consider a database object."""
    if type_ == "table" and name in POSTGIS_OWNED:
        return False
    # Expression indexes (trigram, COALESCE-unique) are hand-written in
    # migrations. Alembic cannot diff their expressions, so comparing them
    # produces a phantom diff on every run. See models/__init__.py.
    if type_ == "index" and name in MIGRATION_OWNED_INDEXES:
        return False
    # geoalchemy2 ships no type information; this call is untyped upstream.
    result: bool = alembic_helpers.include_object(  # type: ignore[no-untyped-call]
        obj, name, type_, reflected, compare_to
    )
    return result
