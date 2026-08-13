"""Record which companies a crawl run touched

Expiry needs this. A job is expired once its own source has missed it twice,
and "missed" is only meaningful relative to the companies a run actually
covered. Without it, a board that drops to zero open roles expires nothing --
the run sees no companies, so it checks no companies, so the stale jobs stay
active forever.

Revision ID: 0003
Revises: 0002
Create Date: 2026-08-13

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "crawl_runs",
        sa.Column(
            "company_ids",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("crawl_runs", "company_ids")
