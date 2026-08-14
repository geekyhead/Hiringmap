"""The normalized shapes adapters produce.

Adapters convert whatever a source gives them into these and nothing else. They
never touch the database, never geocode, never classify. That separation is
what makes each pipeline stage testable on its own.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from hiringmap.enums import EmploymentType, JobSource, SalaryPeriod, WorkMode


@dataclass(frozen=True, slots=True)
class RawLocation:
    """A place as the source described it, before geocoding.

    ``raw`` is always populated -- it is the cache key for the geocoder and the
    thing we fall back to displaying when structured parsing fails.
    """

    raw: str
    locality: str | None = None
    city: str | None = None
    state: str | None = None
    country: str | None = None
    pincode: str | None = None
    #: Some sources (Adzuna, a few JSON-LD pages) hand us coordinates directly.
    lat: float | None = None
    lng: float | None = None
    #: Whether the supplied coordinates actually locate the workplace.
    #:
    #: An aggregator that returns the *city centroid* for every posting is not
    #: giving us an address, and taking it at face value stacks every employer
    #: in the city on one pixel. Sources that only know the city set this False
    #: so the pin is treated as city-level and scattered like any other.
    coordinates_are_precise: bool = True
    is_remote: bool = False

    @property
    def has_coordinates(self) -> bool:
        return self.lat is not None and self.lng is not None


@dataclass(frozen=True, slots=True)
class RawCompany:
    name: str
    website: str | None = None
    careers_url: str | None = None
    logo_url: str | None = None
    industry: str | None = None
    linkedin_url: str | None = None


@dataclass(frozen=True, slots=True)
class RawSalary:
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    currency: str | None = None
    period: SalaryPeriod | None = None

    @property
    def is_published(self) -> bool:
        return self.min_amount is not None or self.max_amount is not None


@dataclass(frozen=True, slots=True)
class RawJob:
    """One posting from one source.

    A posting listing several offices carries several ``locations``. The
    pipeline fans that out into one job row per location, because on a map the
    role genuinely exists in both places and a candidate filtering to Pune must
    see it. Their fingerprints differ by city, so this creates no duplicates.
    """

    source: JobSource
    company: RawCompany
    title: str
    #: Where a candidate actually applies.
    apply_url: str
    #: Where we found it. Often the same as apply_url; kept separately because
    #: job_sources records provenance and jobs.apply_url gets upgraded.
    source_url: str
    source_job_id: str | None = None
    locations: list[RawLocation] = field(default_factory=list)
    #: Capped and stripped by the pipeline, never stored as the source sent it.
    description_text: str | None = None
    employment_type: EmploymentType | None = None
    work_mode: WorkMode | None = None
    experience_min_years: int | None = None
    experience_max_years: int | None = None
    salary: RawSalary | None = None
    posted_at: dt.datetime | None = None
    #: Set by adapters that can tell us a department; used as a classifier hint.
    department: str | None = None

    @property
    def is_remote(self) -> bool:
        if self.work_mode is WorkMode.REMOTE:
            return True
        return bool(self.locations) and all(loc.is_remote for loc in self.locations)


@dataclass(slots=True)
class IngestOutcome:
    """What the pipeline did with a batch, for crawl_runs and the log line."""

    jobs_found: int = 0
    jobs_new: int = 0
    jobs_updated: int = 0
    jobs_expired: int = 0
    jobs_skipped: int = 0
    companies_new: int = 0
    locations_new: int = 0
    errors: list[dict[str, str]] = field(default_factory=list)
    #: Companies this run covered, for crawl_runs.company_ids.
    company_ids: list[int] = field(default_factory=list)

    def record_error(self, stage: str, message: str, *, target: str | None = None) -> None:
        entry = {"stage": stage, "message": message[:500]}
        if target is not None:
            entry["target"] = target
        self.errors.append(entry)

    def merge(self, other: IngestOutcome) -> None:
        self.jobs_found += other.jobs_found
        self.jobs_new += other.jobs_new
        self.jobs_updated += other.jobs_updated
        self.jobs_expired += other.jobs_expired
        self.jobs_skipped += other.jobs_skipped
        self.companies_new += other.companies_new
        self.locations_new += other.locations_new
        self.errors.extend(other.errors)
        self.company_ids = sorted(set(self.company_ids) | set(other.company_ids))
