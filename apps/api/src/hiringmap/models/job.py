"""Jobs and their source provenance."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy.orm import Mapped, mapped_column, relationship

from hiringmap.enums import (
    Domain,
    EmploymentType,
    JobSource,
    JobStatus,
    SalaryPeriod,
    WorkMode,
)
from hiringmap.models.base import Base, TimestampMixin, pg_enum

if TYPE_CHECKING:
    from hiringmap.models.company import Company, CompanyLocation

#: The brief's cap on how much source text we retain. Enforced in the database
#: so no adapter can quietly start republishing whole job descriptions.
SNIPPET_MAX_CHARS = 500


class Job(Base, TimestampMixin):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(
        sa.BigInteger, sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    #: Null for remote roles, which have no pin.
    location_id: Mapped[int | None] = mapped_column(
        sa.BigInteger, sa.ForeignKey("company_locations.id", ondelete="SET NULL")
    )

    title: Mapped[str] = mapped_column(sa.Text, nullable=False)
    #: Lowercased, punctuation- and seniority-stripped. The classifier cache key.
    title_normalized: Mapped[str] = mapped_column(sa.Text, nullable=False)
    domain: Mapped[Domain] = mapped_column(pg_enum(Domain), nullable=False)
    sub_domain: Mapped[str | None] = mapped_column(sa.String(80))
    employment_type: Mapped[EmploymentType | None] = mapped_column(pg_enum(EmploymentType))
    experience_min_years: Mapped[int | None] = mapped_column(sa.SmallInteger)
    experience_max_years: Mapped[int | None] = mapped_column(sa.SmallInteger)
    work_mode: Mapped[WorkMode | None] = mapped_column(pg_enum(WorkMode))

    salary_min: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2))
    salary_max: Mapped[Decimal | None] = mapped_column(sa.Numeric(14, 2))
    salary_currency: Mapped[str | None] = mapped_column(sa.String(3))
    salary_period: Mapped[SalaryPeriod | None] = mapped_column(pg_enum(SalaryPeriod))

    description_snippet: Mapped[str | None] = mapped_column(sa.String(SNIPPET_MAX_CHARS))
    #: Where the candidate actually applies. Always the highest-priority source
    #: seen so far. Never rendered directly on a client anchor -- the client
    #: hits /api/v1/jobs/{id}/apply and we redirect.
    apply_url: Mapped[str] = mapped_column(sa.Text, nullable=False)
    canonical_source: Mapped[JobSource] = mapped_column(pg_enum(JobSource), nullable=False)
    source_job_id: Mapped[str | None] = mapped_column(sa.String(200))
    #: sha256 of company + title + city. Deliberately excludes source_job_id so
    #: the same role arriving from two sources collapses onto one row -- that
    #: is the entire point of the fingerprint. Provenance lives in job_sources.
    fingerprint: Mapped[str] = mapped_column(sa.String(64), nullable=False, unique=True)

    posted_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True))
    first_seen_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )
    last_seen_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )
    expires_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True))
    status: Mapped[JobStatus] = mapped_column(
        pg_enum(JobStatus), nullable=False, server_default=JobStatus.ACTIVE.value
    )

    company: Mapped[Company] = relationship(back_populates="jobs")
    location: Mapped[CompanyLocation | None] = relationship(back_populates="jobs")
    sources: Mapped[list[JobSourceLink]] = relationship(
        back_populates="job", cascade="all, delete-orphan"
    )

    # The GIN trigram index on `title` is created in the migration. See the
    # note in models/company.py.
    __table_args__ = (
        sa.Index("ix_jobs_status_last_seen_at", "status", "last_seen_at"),
        sa.Index("ix_jobs_company_id_domain", "company_id", "domain"),
        # Serves the default map view: active, posted within N days.
        sa.Index("ix_jobs_status_posted_at", "status", "posted_at"),
        # Pin aggregation joins jobs to locations.
        sa.Index("ix_jobs_location_id_status", "location_id", "status"),
        sa.CheckConstraint(
            "salary_max IS NULL OR salary_min IS NULL OR salary_max >= salary_min",
            name="salary_range_ordered",
        ),
        sa.CheckConstraint(
            "experience_max_years IS NULL OR experience_min_years IS NULL "
            "OR experience_max_years >= experience_min_years",
            name="experience_range_ordered",
        ),
        sa.CheckConstraint(
            "experience_min_years IS NULL OR experience_min_years >= 0",
            name="experience_non_negative",
        ),
        # A remote role has no pin; an onsite or hybrid one must have somewhere
        # to be. Enforced here because a mis-set work_mode silently drops a job
        # off the map, which is invisible in the UI and painful to debug.
        sa.CheckConstraint(
            "work_mode = 'remote' OR location_id IS NOT NULL OR work_mode IS NULL",
            name="non_remote_requires_location",
        ),
    )

    def __repr__(self) -> str:
        return f"<Job {self.id} {self.title!r}>"


class JobSourceLink(Base):
    """Every place we have seen a job. Many sources, one job row.

    Keeps dedup auditable: when ``jobs.apply_url`` gets upgraded because a
    higher-priority source appeared, this table still shows where else it lives.
    """

    __tablename__ = "job_sources"

    id: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(
        sa.BigInteger, sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[JobSource] = mapped_column(pg_enum(JobSource), nullable=False)
    source_url: Mapped[str] = mapped_column(sa.Text, nullable=False)
    source_job_id: Mapped[str | None] = mapped_column(sa.String(200))
    seen_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )

    job: Mapped[Job] = relationship(back_populates="sources")

    # A source may only claim a given job once. That constraint needs
    # COALESCE(source_job_id, '') because NULLs would defeat a plain unique
    # index, which makes it an expression index -- so like the trigram indexes
    # it is migration-owned. See MIGRATION_OWNED_INDEXES in models/__init__.py.
    __table_args__ = (sa.Index("ix_job_sources_job_id", "job_id"),)

    def __repr__(self) -> str:
        return f"<JobSourceLink job={self.job_id} source={self.source}>"
