"""Cache the resolved place, not just its coordinates

Storing only lat/lng meant a cache hit had to re-derive the city name from the
raw string, which is positional and unreliable ("Bengaluru, Whitefield" parses
city-first, "Whitefield, Bengaluru" locality-first). The gazetteer resolves both
correctly, but the cache path skipped it -- so the same location produced
"Bengaluru" on a cold run and "Whitefield" on a warm one.

Since the city is part of the job fingerprint, that silently duplicated every
affected job on the second crawl and expired the original. Caching the resolved
place fixes it at the source.

Revision ID: 0004
Revises: 0003
Create Date: 2026-08-13

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("geocode_cache", sa.Column("city", sa.String(length=160), nullable=True))
    op.add_column("geocode_cache", sa.Column("locality", sa.String(length=160), nullable=True))
    op.add_column("geocode_cache", sa.Column("state", sa.String(length=120), nullable=True))
    op.add_column("geocode_cache", sa.Column("label", sa.Text(), nullable=True))
    # Existing rows predate resolved names. Clearing them costs one lookup each
    # and guarantees no half-populated entry survives.
    op.execute(sa.text("DELETE FROM geocode_cache WHERE lat IS NOT NULL"))


def downgrade() -> None:
    op.drop_column("geocode_cache", "label")
    op.drop_column("geocode_cache", "state")
    op.drop_column("geocode_cache", "locality")
    op.drop_column("geocode_cache", "city")
