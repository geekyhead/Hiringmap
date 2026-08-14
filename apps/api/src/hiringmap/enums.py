"""Enumerations shared by the models, the API, and the ingestion pipeline.

Every enum here is backed by a native PostgreSQL type. The type name is on the
enum as ``__pg_name__`` so models and migrations cannot disagree about it.

These are mirrored in ``packages/shared-types/src/enums.ts``. A test asserts the
two stay in sync, so add members in both places or CI will tell you.
"""

from __future__ import annotations

from enum import StrEnum


class Domain(StrEnum):
    """Job family. The primary grouping in the company drawer."""

    __pg_name__ = "job_domain"

    ENGINEERING = "engineering"
    DATA_AI = "data_ai"
    PRODUCT = "product"
    DESIGN = "design"
    SALES = "sales"
    MARKETING = "marketing"
    FINANCE = "finance"
    HR = "hr"
    OPERATIONS = "operations"
    LEGAL = "legal"
    SUPPORT = "support"
    RESEARCH = "research"
    OTHER = "other"


class WorkMode(StrEnum):
    __pg_name__ = "work_mode"

    ONSITE = "onsite"
    HYBRID = "hybrid"
    REMOTE = "remote"


class JobStatus(StrEnum):
    __pg_name__ = "job_status"

    ACTIVE = "active"
    EXPIRED = "expired"
    DEAD_LINK = "dead_link"


class JobSource(StrEnum):
    """Where a posting came from.

    One member per adapter, including adapters not built yet, so bringing an
    adapter online never needs a migration. Dedup priority is *not* encoded
    here -- it lives on the adapter as ``priority`` and is derived from
    :data:`SOURCE_PRIORITY` below.
    """

    __pg_name__ = "job_source"

    # Tier 0: the company's own careers page, highest trust.
    COMPANY_CAREERS = "company_careers"
    # Tier 1: public ATS board APIs.
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    WORKABLE = "workable"
    SMARTRECRUITERS = "smartrecruiters"
    RECRUITEE = "recruitee"
    TEAMTAILOR = "teamtailor"
    PERSONIO = "personio"
    WORKDAY = "workday"
    DARWINBOX = "darwinbox"
    KEKA = "keka"
    ZOHO_RECRUIT = "zoho_recruit"
    FRESHTEAM = "freshteam"
    # Tier 2: schema.org JobPosting scraped from a careers page.
    JSONLD_CAREERS = "jsonld_careers"
    # Tier 3: licensed aggregators.
    JSEARCH = "jsearch"
    ADZUNA = "adzuna"
    JOOBLE = "jooble"
    CAREERJET = "careerjet"
    # Tier 4: reserved for signed data partnerships. No adapter exists.
    NAUKRI_PARTNER = "naukri_partner"
    FOUNDIT_PARTNER = "foundit_partner"
    LINKEDIN_PARTNER = "linkedin_partner"
    # Development fixtures.
    SEED = "seed"


#: Lower wins when two sources describe the same job. Drives which ``apply_url``
#: we keep and what ``jobs.canonical_source`` says.
SOURCE_PRIORITY: dict[JobSource, int] = {
    JobSource.COMPANY_CAREERS: 10,
    JobSource.JSONLD_CAREERS: 20,
    JobSource.GREENHOUSE: 30,
    JobSource.LEVER: 30,
    JobSource.ASHBY: 30,
    JobSource.WORKABLE: 30,
    JobSource.SMARTRECRUITERS: 30,
    JobSource.RECRUITEE: 30,
    JobSource.TEAMTAILOR: 30,
    JobSource.PERSONIO: 30,
    JobSource.WORKDAY: 30,
    JobSource.DARWINBOX: 30,
    JobSource.KEKA: 30,
    JobSource.ZOHO_RECRUIT: 30,
    JobSource.FRESHTEAM: 30,
    JobSource.NAUKRI_PARTNER: 40,
    JobSource.FOUNDIT_PARTNER: 40,
    JobSource.LINKEDIN_PARTNER: 40,
    JobSource.JSEARCH: 50,
    JobSource.ADZUNA: 50,
    JobSource.JOOBLE: 50,
    JobSource.CAREERJET: 50,
    JobSource.SEED: 99,
}


class GeocodeConfidence(StrEnum):
    """How precisely we resolved a location.

    ``CITY`` pins are snapped to a tech-hub centroid and jittered, and the UI
    must badge them as approximate.
    """

    __pg_name__ = "geocode_confidence"

    EXACT = "exact"
    LOCALITY = "locality"
    CITY = "city"


class CompanySizeBucket(StrEnum):
    __pg_name__ = "company_size_bucket"

    S1_10 = "1-10"
    S11_50 = "11-50"
    S51_200 = "51-200"
    S201_500 = "201-500"
    S501_1000 = "501-1000"
    S1001_5000 = "1001-5000"
    S5001_10000 = "5001-10000"
    S10001_PLUS = "10001+"


class EmploymentType(StrEnum):
    """Aligned with schema.org ``employmentType`` so the JSON-LD adapter maps
    straight through."""

    __pg_name__ = "employment_type"

    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    INTERNSHIP = "internship"
    TEMPORARY = "temporary"
    OTHER = "other"


class SalaryPeriod(StrEnum):
    __pg_name__ = "salary_period"

    HOUR = "hour"
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    YEAR = "year"


class CrawlStatus(StrEnum):
    __pg_name__ = "crawl_status"

    RUNNING = "running"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


class ClassificationMethod(StrEnum):
    __pg_name__ = "classification_method"

    RULE = "rule"
    LLM = "llm"
    MANUAL = "manual"


#: Every enum that owns a PostgreSQL type. The baseline migration creates these.
PG_ENUMS: tuple[type[StrEnum], ...] = (
    Domain,
    WorkMode,
    JobStatus,
    JobSource,
    GeocodeConfidence,
    CompanySizeBucket,
    EmploymentType,
    SalaryPeriod,
    CrawlStatus,
    ClassificationMethod,
)
