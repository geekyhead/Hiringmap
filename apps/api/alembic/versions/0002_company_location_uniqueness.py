"""Unique (company_id, label) on company_locations

The ingestion pipeline upserts a company's offices on every run. Without a
unique constraint that has to be a select-then-insert, which races two adapters
against each other and duplicates offices. With it, ON CONFLICT does the work
in one statement.

Revision ID: 0002
Revises: 0001
Create Date: 2026-08-13

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Collapse any duplicates a pre-constraint run may have created, keeping
    # the oldest row so existing job.location_id references stay valid.
    op.execute(
        sa.text(
            """
            WITH ranked AS (
                SELECT id,
                       row_number() OVER (
                           PARTITION BY company_id, label ORDER BY id
                       ) AS position,
                       first_value(id) OVER (
                           PARTITION BY company_id, label ORDER BY id
                       ) AS keeper
                FROM company_locations
            )
            UPDATE jobs
            SET location_id = ranked.keeper
            FROM ranked
            WHERE jobs.location_id = ranked.id AND ranked.position > 1
            """
        )
    )
    op.execute(
        sa.text(
            """
            DELETE FROM company_locations
            WHERE id IN (
                SELECT id FROM (
                    SELECT id, row_number() OVER (
                        PARTITION BY company_id, label ORDER BY id
                    ) AS position
                    FROM company_locations
                ) duplicates
                WHERE position > 1
            )
            """
        )
    )
    op.create_unique_constraint(
        "uq_company_locations_company_id_label",
        "company_locations",
        ["company_id", "label"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_company_locations_company_id_label", "company_locations", type_="unique")
