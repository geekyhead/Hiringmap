"""Baseline schema

Companies, locations, jobs, source provenance, and the operational caches.

Enum values are written out literally rather than imported from
``hiringmap.enums``. A migration is a frozen snapshot: when the application
enums grow a member, a new migration does ALTER TYPE ... ADD VALUE. Coupling
this file to live code would silently rewrite history.

Revision ID: 0001
Revises:
Create Date: 2026-08-12

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from geoalchemy2 import Geography
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _enum(name: str, *values: str) -> postgresql.ENUM:
    return postgresql.ENUM(*values, name=name, create_type=False)


JOB_DOMAIN = _enum(
    "job_domain",
    "engineering",
    "data_ai",
    "product",
    "design",
    "sales",
    "marketing",
    "finance",
    "hr",
    "operations",
    "legal",
    "support",
    "research",
    "other",
)
WORK_MODE = _enum("work_mode", "onsite", "hybrid", "remote")
JOB_STATUS = _enum("job_status", "active", "expired", "dead_link")
JOB_SOURCE = _enum(
    "job_source",
    "company_careers",
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "smartrecruiters",
    "recruitee",
    "teamtailor",
    "personio",
    "darwinbox",
    "keka",
    "zoho_recruit",
    "freshteam",
    "jsonld_careers",
    "adzuna",
    "jooble",
    "careerjet",
    "naukri_partner",
    "foundit_partner",
    "linkedin_partner",
    "seed",
)
GEOCODE_CONFIDENCE = _enum("geocode_confidence", "exact", "locality", "city")
COMPANY_SIZE_BUCKET = _enum(
    "company_size_bucket",
    "1-10",
    "11-50",
    "51-200",
    "201-500",
    "501-1000",
    "1001-5000",
    "5001-10000",
    "10001+",
)
EMPLOYMENT_TYPE = _enum(
    "employment_type",
    "full_time",
    "part_time",
    "contract",
    "internship",
    "temporary",
    "other",
)
SALARY_PERIOD = _enum("salary_period", "hour", "day", "week", "month", "year")
CRAWL_STATUS = _enum("crawl_status", "running", "success", "partial", "failed")
CLASSIFICATION_METHOD = _enum("classification_method", "rule", "llm", "manual")

ALL_ENUMS = (
    JOB_DOMAIN,
    WORK_MODE,
    JOB_STATUS,
    JOB_SOURCE,
    GEOCODE_CONFIDENCE,
    COMPANY_SIZE_BUCKET,
    EMPLOYMENT_TYPE,
    SALARY_PERIOD,
    CRAWL_STATUS,
    CLASSIFICATION_METHOD,
)


def upgrade() -> None:
    bind = op.get_bind()

    # postgis: geography columns and the GIST index behind every bbox query.
    # pg_trgm: fuzzy search over company names and job titles.
    op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    for enum in ALL_ENUMS:
        enum.create(bind, checkfirst=False)

    # -- companies -----------------------------------------------------------
    op.create_table(
        "companies",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("slug", sa.String(length=160), nullable=False),
        sa.Column("website", sa.Text(), nullable=True),
        sa.Column("careers_url", sa.Text(), nullable=True),
        sa.Column("logo_url", sa.Text(), nullable=True),
        sa.Column("logo_source", sa.String(length=64), nullable=True),
        sa.Column("industry", sa.String(length=120), nullable=True),
        sa.Column("size_bucket", COMPANY_SIZE_BUCKET, nullable=True),
        sa.Column("linkedin_url", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name="pk_companies"),
        sa.UniqueConstraint("slug", name="uq_companies_slug"),
    )
    op.create_index(
        "ix_companies_name_trgm",
        "companies",
        [sa.text("name gin_trgm_ops")],
        postgresql_using="gin",
    )

    # -- company_locations ---------------------------------------------------
    op.create_table(
        "company_locations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("address_raw", sa.Text(), nullable=True),
        sa.Column("locality", sa.String(length=160), nullable=True),
        sa.Column("city", sa.String(length=160), nullable=True),
        sa.Column("city_normalized", sa.String(length=160), nullable=True),
        sa.Column("state", sa.String(length=120), nullable=True),
        sa.Column("pincode", sa.String(length=12), nullable=True),
        sa.Column(
            "geom",
            Geography(
                geometry_type="POINT",
                srid=4326,
                spatial_index=False,
                from_text="ST_GeogFromText",
                name="geography",
            ),
            nullable=False,
        ),
        sa.Column("geocode_confidence", GEOCODE_CONFIDENCE, nullable=False),
        sa.Column("geocode_source", sa.String(length=64), nullable=True),
        sa.Column("is_hq", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name="fk_company_locations_company_id_companies",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_company_locations"),
    )
    op.create_index("ix_company_locations_company_id", "company_locations", ["company_id"])
    op.create_index(
        "ix_company_locations_city_normalized", "company_locations", ["city_normalized"]
    )
    op.create_index(
        "ix_company_locations_geom", "company_locations", ["geom"], postgresql_using="gist"
    )

    # -- jobs ----------------------------------------------------------------
    op.create_table(
        "jobs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("company_id", sa.BigInteger(), nullable=False),
        sa.Column("location_id", sa.BigInteger(), nullable=True),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("title_normalized", sa.Text(), nullable=False),
        sa.Column("domain", JOB_DOMAIN, nullable=False),
        sa.Column("sub_domain", sa.String(length=80), nullable=True),
        sa.Column("employment_type", EMPLOYMENT_TYPE, nullable=True),
        sa.Column("experience_min_years", sa.SmallInteger(), nullable=True),
        sa.Column("experience_max_years", sa.SmallInteger(), nullable=True),
        sa.Column("work_mode", WORK_MODE, nullable=True),
        sa.Column("salary_min", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("salary_max", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("salary_currency", sa.String(length=3), nullable=True),
        sa.Column("salary_period", SALARY_PERIOD, nullable=True),
        sa.Column("description_snippet", sa.String(length=500), nullable=True),
        sa.Column("apply_url", sa.Text(), nullable=False),
        sa.Column("canonical_source", JOB_SOURCE, nullable=False),
        sa.Column("source_job_id", sa.String(length=200), nullable=True),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", JOB_STATUS, server_default="active", nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["company_id"],
            ["companies.id"],
            name="fk_jobs_company_id_companies",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["location_id"],
            ["company_locations.id"],
            name="fk_jobs_location_id_company_locations",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_jobs"),
        sa.UniqueConstraint("fingerprint", name="uq_jobs_fingerprint"),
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
        sa.CheckConstraint(
            "work_mode = 'remote' OR location_id IS NOT NULL OR work_mode IS NULL",
            name="non_remote_requires_location",
        ),
    )
    op.create_index("ix_jobs_status_last_seen_at", "jobs", ["status", "last_seen_at"])
    op.create_index("ix_jobs_company_id_domain", "jobs", ["company_id", "domain"])
    op.create_index("ix_jobs_status_posted_at", "jobs", ["status", "posted_at"])
    op.create_index("ix_jobs_location_id_status", "jobs", ["location_id", "status"])
    op.create_index(
        "ix_jobs_title_trgm",
        "jobs",
        [sa.text("title gin_trgm_ops")],
        postgresql_using="gin",
    )

    # -- job_sources ---------------------------------------------------------
    op.create_table(
        "job_sources",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.BigInteger(), nullable=False),
        sa.Column("source", JOB_SOURCE, nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("source_job_id", sa.String(length=200), nullable=True),
        sa.Column(
            "seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name="fk_job_sources_job_id_jobs", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_job_sources"),
    )
    op.create_index("ix_job_sources_job_id", "job_sources", ["job_id"])
    # COALESCE so a NULL source_job_id still collides with another NULL one.
    op.create_index(
        "uq_job_sources_job_id_source_source_job_id",
        "job_sources",
        ["job_id", "source", sa.text("coalesce(source_job_id, '')")],
        unique=True,
    )

    # -- crawl_runs ----------------------------------------------------------
    op.create_table(
        "crawl_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("adapter", sa.String(length=64), nullable=False),
        sa.Column("target", sa.String(length=200), nullable=True),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", CRAWL_STATUS, nullable=False),
        sa.Column("jobs_found", sa.Integer(), server_default="0", nullable=False),
        sa.Column("jobs_new", sa.Integer(), server_default="0", nullable=False),
        sa.Column("jobs_updated", sa.Integer(), server_default="0", nullable=False),
        sa.Column("jobs_expired", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "errors",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_crawl_runs"),
    )
    op.create_index("ix_crawl_runs_adapter_started_at", "crawl_runs", ["adapter", "started_at"])
    op.create_index("ix_crawl_runs_status_started_at", "crawl_runs", ["status", "started_at"])

    # -- geocode_cache -------------------------------------------------------
    op.create_table(
        "geocode_cache",
        sa.Column("query_hash", sa.String(length=64), nullable=False),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("lat", sa.Double(), nullable=True),
        sa.Column("lng", sa.Double(), nullable=True),
        sa.Column("confidence", GEOCODE_CONFIDENCE, nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("query_hash", name="pk_geocode_cache"),
        sa.CheckConstraint("(lat IS NULL) = (lng IS NULL)", name="lat_lng_both_or_neither"),
        sa.CheckConstraint("lat IS NULL OR (lat BETWEEN -90 AND 90)", name="lat_in_range"),
        sa.CheckConstraint("lng IS NULL OR (lng BETWEEN -180 AND 180)", name="lng_in_range"),
    )

    # -- title_classifications -----------------------------------------------
    op.create_table(
        "title_classifications",
        sa.Column("title_normalized", sa.Text(), nullable=False),
        sa.Column("domain", JOB_DOMAIN, nullable=False),
        sa.Column("sub_domain", sa.String(length=80), nullable=True),
        sa.Column("method", CLASSIFICATION_METHOD, nullable=False),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("title_normalized", name="pk_title_classifications"),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence BETWEEN 0 AND 1)",
            name="confidence_in_range",
        ),
    )
    op.create_index("ix_title_classifications_method", "title_classifications", ["method"])

    # -- apply_clicks --------------------------------------------------------
    op.create_table(
        "apply_clicks",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("job_id", sa.BigInteger(), nullable=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "clicked_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("referrer", sa.Text(), nullable=True),
        sa.Column("user_agent_hash", sa.String(length=64), nullable=True),
        sa.ForeignKeyConstraint(
            ["job_id"], ["jobs.id"], name="fk_apply_clicks_job_id_jobs", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_apply_clicks"),
    )
    op.create_index("ix_apply_clicks_job_id_clicked_at", "apply_clicks", ["job_id", "clicked_at"])
    op.create_index("ix_apply_clicks_clicked_at", "apply_clicks", ["clicked_at"])
    op.create_index("ix_apply_clicks_user_id", "apply_clicks", ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()

    op.drop_table("apply_clicks")
    op.drop_table("title_classifications")
    op.drop_table("geocode_cache")
    op.drop_table("crawl_runs")
    op.drop_table("job_sources")
    op.drop_table("jobs")
    op.drop_table("company_locations")
    op.drop_table("companies")

    for enum in reversed(ALL_ENUMS):
        enum.drop(bind, checkfirst=False)

    # Extensions are left in place: other databases on the same cluster may
    # depend on them, and dropping postgis is never what a rollback wants.
