"""SQLAlchemy models.

Importing this package registers every table on ``Base.metadata``, which is
what Alembic's autogenerate and the schema-drift test rely on. Add a new model
module here or it will be invisible to both.
"""

from __future__ import annotations

from hiringmap.models.analytics import ApplyClick
from hiringmap.models.base import Base, TimestampMixin, pg_enum, pg_enum_name
from hiringmap.models.company import Company, CompanyLocation
from hiringmap.models.crawl import CrawlRun, GeocodeCache, TitleClassification
from hiringmap.models.job import SNIPPET_MAX_CHARS, Job, JobSourceLink

#: Indexes that exist in the database but are deliberately absent from the
#: model metadata, because Alembic cannot diff expression indexes without
#: proposing a drop-and-recreate on every single autogenerate run.
#:
#: These are created and dropped by hand in migrations. env.py excludes them
#: from comparison so tests/test_migrations.py stays meaningful for everything
#: else. If you add an expression index, add its name here too.
MIGRATION_OWNED_INDEXES: frozenset[str] = frozenset(
    {
        "ix_companies_name_trgm",
        "ix_jobs_title_trgm",
        "uq_job_sources_job_id_source_source_job_id",
    }
)

__all__ = [
    "MIGRATION_OWNED_INDEXES",
    "SNIPPET_MAX_CHARS",
    "ApplyClick",
    "Base",
    "Company",
    "CompanyLocation",
    "CrawlRun",
    "GeocodeCache",
    "Job",
    "JobSourceLink",
    "TimestampMixin",
    "TitleClassification",
    "pg_enum",
    "pg_enum_name",
]
