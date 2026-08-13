"""Click analytics."""

from __future__ import annotations

import datetime as dt
import uuid

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column

from hiringmap.models.base import Base


class ApplyClick(Base):
    """One outbound apply. The only conversion signal we have.

    Rows outlive the job: if a job row is ever hard-deleted, job_id goes NULL
    rather than taking the click history with it.
    """

    __tablename__ = "apply_clicks"

    id: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[int | None] = mapped_column(
        sa.BigInteger, sa.ForeignKey("jobs.id", ondelete="SET NULL")
    )
    #: Supabase auth user. No FK -- that table lives in another system. Null for
    #: anonymous clicks, which is the common case since the map is public.
    user_id: Mapped[uuid.UUID | None] = mapped_column(postgresql.UUID(as_uuid=True))
    clicked_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )
    referrer: Mapped[str | None] = mapped_column(sa.Text)
    #: Hashed, not stored raw. We want bot filtering, not fingerprinting.
    user_agent_hash: Mapped[str | None] = mapped_column(sa.String(64))

    __table_args__ = (
        sa.Index("ix_apply_clicks_job_id_clicked_at", "job_id", "clicked_at"),
        sa.Index("ix_apply_clicks_clicked_at", "clicked_at"),
        sa.Index("ix_apply_clicks_user_id", "user_id"),
    )

    def __repr__(self) -> str:
        return f"<ApplyClick job={self.job_id} at={self.clicked_at}>"
