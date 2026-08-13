"""Companies and the physical places they hire into."""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

import sqlalchemy as sa
from geoalchemy2 import Geography
from sqlalchemy.orm import Mapped, mapped_column, relationship

from hiringmap.enums import CompanySizeBucket, GeocodeConfidence
from hiringmap.models.base import Base, TimestampMixin, pg_enum

if TYPE_CHECKING:
    from hiringmap.models.job import Job


class Company(Base, TimestampMixin):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(sa.Text, nullable=False)
    slug: Mapped[str] = mapped_column(sa.String(160), nullable=False, unique=True)
    website: Mapped[str | None] = mapped_column(sa.Text)
    careers_url: Mapped[str | None] = mapped_column(sa.Text)
    #: Our own CDN URL once the logo has been fetched and stored. Never a
    #: third-party URL rendered directly by the client.
    logo_url: Mapped[str | None] = mapped_column(sa.Text)
    logo_source: Mapped[str | None] = mapped_column(sa.String(64))
    industry: Mapped[str | None] = mapped_column(sa.String(120))
    size_bucket: Mapped[CompanySizeBucket | None] = mapped_column(pg_enum(CompanySizeBucket))
    linkedin_url: Mapped[str | None] = mapped_column(sa.Text)

    locations: Mapped[list[CompanyLocation]] = relationship(
        back_populates="company", cascade="all, delete-orphan"
    )
    jobs: Mapped[list[Job]] = relationship(back_populates="company", cascade="all, delete-orphan")

    # The GIN trigram index on `name` is created in the migration, not here:
    # Alembic cannot reliably diff expression indexes, and declaring it in the
    # model makes every autogenerate run propose dropping and recreating it.
    # See alembic/env.py:include_object.

    def __repr__(self) -> str:
        return f"<Company {self.slug}>"


class CompanyLocation(Base):
    """One office. A company hiring in Bengaluru and Pune has two rows."""

    __tablename__ = "company_locations"

    id: Mapped[int] = mapped_column(sa.BigInteger, primary_key=True, autoincrement=True)
    company_id: Mapped[int] = mapped_column(
        sa.BigInteger, sa.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False
    )
    #: Human label for the drawer, e.g. "Bengaluru, Whitefield".
    label: Mapped[str] = mapped_column(sa.Text, nullable=False)
    address_raw: Mapped[str | None] = mapped_column(sa.Text)
    locality: Mapped[str | None] = mapped_column(sa.String(160))
    city: Mapped[str | None] = mapped_column(sa.String(160))
    #: Canonical city after alias resolution (Bangalore -> Bengaluru). All
    #: joins, filters, and the dedup fingerprint use this, never `city`.
    city_normalized: Mapped[str | None] = mapped_column(sa.String(160))
    state: Mapped[str | None] = mapped_column(sa.String(120))
    pincode: Mapped[str | None] = mapped_column(sa.String(12))
    geom: Mapped[str] = mapped_column(
        Geography(geometry_type="POINT", srid=4326, spatial_index=False), nullable=False
    )
    geocode_confidence: Mapped[GeocodeConfidence] = mapped_column(
        pg_enum(GeocodeConfidence), nullable=False
    )
    geocode_source: Mapped[str | None] = mapped_column(sa.String(64))
    is_hq: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, server_default=sa.false())
    created_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
    )

    company: Mapped[Company] = relationship(back_populates="locations")
    jobs: Mapped[list[Job]] = relationship(back_populates="location")

    __table_args__ = (
        sa.Index("ix_company_locations_geom", "geom", postgresql_using="gist"),
        sa.Index("ix_company_locations_company_id", "company_id"),
        sa.Index("ix_company_locations_city_normalized", "city_normalized"),
        # Lets the pipeline upsert offices with ON CONFLICT instead of racing
        # a select against an insert.
        sa.UniqueConstraint("company_id", "label", name="uq_company_locations_company_id_label"),
    )

    def __repr__(self) -> str:
        return f"<CompanyLocation {self.company_id} {self.label!r}>"
