"""Response models. These are the contract the frontend types mirror."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from hiringmap.enums import (
    CompanySizeBucket,
    Domain,
    EmploymentType,
    GeocodeConfidence,
    JobSource,
    SalaryPeriod,
    WorkMode,
)

# --------------------------------------------------------------------- map


class CompanyPin(BaseModel):
    """One company at one location. Rendered as a logo chip with a count."""

    kind: Literal["company"] = "company"
    company_slug: str
    name: str
    logo_url: str | None
    location_id: int
    label: str
    lat: float
    lng: float
    open_jobs: int
    top_domains: list[Domain]
    #: `city` means the pin is a jittered tech-hub centroid, and the UI must
    #: badge it as approximate rather than implying a street address.
    geocode_confidence: GeocodeConfidence


class AreaPin(BaseModel):
    """A state or city rollup, for zoomed-out views."""

    kind: Literal["state", "city"]
    name: str
    lat: float
    lng: float
    companies: int
    jobs: int


class ClusterPin(BaseModel):
    """A grid cell standing in for more pins than we will send."""

    kind: Literal["cluster"] = "cluster"
    lat: float
    lng: float
    companies: int
    jobs: int


class MapPinsResponse(BaseModel):
    level: Literal["state", "city", "company", "cluster"]
    #: True when the response is grid cells rather than individual pins.
    clustered: bool
    #: Companies (or areas) represented, including any collapsed into clusters.
    total_companies: int
    total_jobs: int
    pins: list[CompanyPin | AreaPin | ClusterPin]


# ----------------------------------------------------------------- company


class JobSummary(BaseModel):
    id: int
    title: str
    domain: Domain
    sub_domain: str | None
    work_mode: WorkMode | None
    employment_type: EmploymentType | None
    experience_min_years: int | None
    experience_max_years: int | None
    salary_min: Decimal | None
    salary_max: Decimal | None
    salary_currency: str | None
    salary_period: SalaryPeriod | None
    posted_at: dt.datetime | None
    location_label: str | None
    #: Always our own redirect, never the third-party URL. Routing through us
    #: is what gives click analytics and lets a dead link be repaired without
    #: a deploy.
    apply_path: str


class DomainGroup(BaseModel):
    domain: Domain
    count: int
    jobs: list[JobSummary]


class CompanyLocationSummary(BaseModel):
    id: int
    label: str
    city: str | None
    state: str | None
    lat: float
    lng: float
    geocode_confidence: GeocodeConfidence
    open_jobs: int


class CompanyDetail(BaseModel):
    slug: str
    name: str
    website: str | None
    careers_url: str | None
    logo_url: str | None
    industry: str | None
    size_bucket: CompanySizeBucket | None
    linkedin_url: str | None
    total_open_jobs: int
    locations: list[CompanyLocationSummary]
    #: Present when the request named a location_id.
    selected_location: CompanyLocationSummary | None
    groups: list[DomainGroup]
    remote_jobs: list[JobSummary]


# --------------------------------------------------------------------- job


class JobDetail(BaseModel):
    id: int
    title: str
    domain: Domain
    sub_domain: str | None
    description_snippet: str | None
    work_mode: WorkMode | None
    employment_type: EmploymentType | None
    experience_min_years: int | None
    experience_max_years: int | None
    salary_min: Decimal | None
    salary_max: Decimal | None
    salary_currency: str | None
    salary_period: SalaryPeriod | None
    posted_at: dt.datetime | None
    canonical_source: JobSource
    apply_path: str
    company: CompanySummary
    location: CompanyLocationSummary | None


class CompanySummary(BaseModel):
    slug: str
    name: str
    logo_url: str | None
    industry: str | None
    size_bucket: CompanySizeBucket | None


# ------------------------------------------------------------------- meta


class DomainFacet(BaseModel):
    domain: Domain
    label: str
    count: int


class CityFacet(BaseModel):
    city: str
    state: str | None
    lat: float
    lng: float
    companies: int
    jobs: int


class FiltersMeta(BaseModel):
    domains: list[DomainFacet]
    cities: list[CityFacet]
    work_modes: dict[str, int]
    total_jobs: int
    total_companies: int
    #: What the map hides by default, so the UI can say so.
    default_posted_within_days: int


class RoleSuggestion(BaseModel):
    """A job title the user can search for, with how many openings match.

    Distinct from a place: picking one filters the map rather than moving the
    camera, so the count is what the filter will yield everywhere, not what is
    in view.
    """

    title: str
    open_jobs: int = 0
    #: The dominant domain for this title, so the UI can colour it like a pin.
    domain: Domain | None = None


class PlaceSuggestion(BaseModel):
    name: str
    kind: Literal["city", "locality"]
    city: str | None
    state: str | None
    lat: float
    lng: float
    #: Zoom the camera should fly to.
    zoom: int = Field(default=11)
    open_jobs: int = 0
