"""Add the workday job source

Workday is what large enterprises run, which is where the job volume is. Its
`/wday/cxs/{tenant}/{site}/jobs` endpoint is public, paginated, and permitted
by the tenants' robots.txt.

A new enum member needs a migration because `job_source` is a native
PostgreSQL type; the baseline is frozen and does not get edited.

Revision ID: 0005
Revises: 0004
Create Date: 2026-08-14

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ALTER TYPE ... ADD VALUE cannot run inside a transaction block on older
    # servers; on PG 12+ it can, as long as the value is not used in the same
    # transaction. We only add it here and use it on the next crawl.
    # AFTER 'personio' keeps the database's enum order matching hiringmap.enums.
    # A bare ADD VALUE appends to the end, which makes the two disagree and
    # changes how ORDER BY on the column sorts.
    op.execute("ALTER TYPE job_source ADD VALUE IF NOT EXISTS 'workday' AFTER 'personio'")


def downgrade() -> None:
    # PostgreSQL cannot drop an enum value. Removing it would mean recreating
    # the type and rewriting every column that uses it, which is far more
    # destructive than leaving an unused label in place.
    pass
