"""Operational tables: crawl bookkeeping, geocode cache, classifier cache."""

from __future__ import annotations

import datetime as dt
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Mapped, mapped_column

from hiringmap.enums import ClassificationMethod, CrawlStatus, Domain, GeocodeConfidence
from hiringmap.models.base import Base, pg_enum


class CrawlRun(Base):
    """One adapter execution against one target. Feeds the Phase 4 health dashboard."""

    __tablename__ = "crawl_runs"

    id: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    adapter: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    #: Company slug or ATS board token, depending on the adapter.
    target: Mapped[str | None] = mapped_column(sa.String(200))
    started_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )
    finished_at: Mapped[dt.datetime | None] = mapped_column(sa.DateTime(timezone=True))
    status: Mapped[CrawlStatus] = mapped_column(pg_enum(CrawlStatus), nullable=False)
    jobs_found: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    jobs_new: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    jobs_updated: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    jobs_expired: Mapped[int] = mapped_column(sa.Integer, nullable=False, server_default="0")
    errors: Mapped[list[dict[str, Any]]] = mapped_column(
        postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
    )
    #: Companies this run covered. Expiry compares against the previous run's
    #: coverage, so a board that drops to zero roles still expires them.
    company_ids: Mapped[list[int]] = mapped_column(
        postgresql.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")
    )

    # No DESC in these: a btree scans backwards just as happily, and declaring
    # a direction turns them into expression indexes that Alembic cannot diff.
    __table_args__ = (
        sa.Index("ix_crawl_runs_adapter_started_at", "adapter", "started_at"),
        sa.Index("ix_crawl_runs_status_started_at", "status", "started_at"),
    )

    def __repr__(self) -> str:
        return f"<CrawlRun {self.adapter}/{self.target} {self.status}>"


class GeocodeCache(Base):
    """Every location string we have ever resolved.

    Checked before any network call. This is what keeps us inside the public
    Nominatim rate limit while still ingesting thousands of jobs.
    """

    __tablename__ = "geocode_cache"

    #: sha256 of the normalized query text.
    query_hash: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    query_text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    lat: Mapped[float | None] = mapped_column(sa.Double)
    lng: Mapped[float | None] = mapped_column(sa.Double)
    confidence: Mapped[GeocodeConfidence | None] = mapped_column(pg_enum(GeocodeConfidence))
    provider: Mapped[str] = mapped_column(sa.String(64), nullable=False)
    # The resolved place, not just where it is. The city is part of the job
    # fingerprint, so re-deriving it on a cache hit would make dedup depend on
    # whether the cache was warm.
    city: Mapped[str | None] = mapped_column(sa.String(160))
    locality: Mapped[str | None] = mapped_column(sa.String(160))
    state: Mapped[str | None] = mapped_column(sa.String(120))
    label: Mapped[str | None] = mapped_column(sa.Text)
    created_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )

    __table_args__ = (
        # A cached miss is still a cache hit. Null coordinates mean "we asked,
        # nobody knew" and must not trigger another lookup.
        sa.CheckConstraint(
            "(lat IS NULL) = (lng IS NULL)",
            name="lat_lng_both_or_neither",
        ),
        sa.CheckConstraint("lat IS NULL OR (lat BETWEEN -90 AND 90)", name="lat_in_range"),
        sa.CheckConstraint("lng IS NULL OR (lng BETWEEN -180 AND 180)", name="lng_in_range"),
    )

    def __repr__(self) -> str:
        return f"<GeocodeCache {self.query_text!r}>"


class TitleClassification(Base):
    """Domain per distinct normalized title, decided once and reused forever.

    Rules populate most of this. The LLM fallback writes here too, which is
    what makes "one LLM call per distinct title, ever" true.
    """

    __tablename__ = "title_classifications"

    title_normalized: Mapped[str] = mapped_column(sa.Text, primary_key=True)
    domain: Mapped[Domain] = mapped_column(pg_enum(Domain), nullable=False)
    sub_domain: Mapped[str | None] = mapped_column(sa.String(80))
    method: Mapped[ClassificationMethod] = mapped_column(
        pg_enum(ClassificationMethod), nullable=False
    )
    confidence: Mapped[float | None] = mapped_column(sa.Float)
    created_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )

    __table_args__ = (
        sa.Index("ix_title_classifications_method", "method"),
        sa.CheckConstraint(
            "confidence IS NULL OR (confidence BETWEEN 0 AND 1)", name="confidence_in_range"
        ),
    )

    def __repr__(self) -> str:
        return f"<TitleClassification {self.title_normalized!r} -> {self.domain}>"
