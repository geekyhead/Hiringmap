"""Add the jsearch job source

A Tier 3 aggregator (OpenWeb Ninja, via api.market). Sits at priority 50, below
every ATS board, so where a job also exists on a company's own board the direct
apply link wins and this only adds provenance.

Revision ID: 0006
Revises: 0005
Create Date: 2026-08-14

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # BEFORE 'adzuna' keeps the database's enum order matching hiringmap.enums.
    op.execute("ALTER TYPE job_source ADD VALUE IF NOT EXISTS 'jsearch' BEFORE 'adzuna'")


def downgrade() -> None:
    # PostgreSQL cannot drop an enum value without recreating the type.
    pass
