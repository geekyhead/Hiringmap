"""Development seed data.

Every company here is invented and every apply URL points at ``.invalid``.
Nothing in this file is a real job posting, and none of it may be presented as
one -- it exists so the map has shapes to render before the ingestion pipeline
is built. Rows carry ``canonical_source = 'seed'`` so they are trivial to find
and delete.

The coordinates, on the other hand, are real tech-hub centroids and become the
first entries of the Phase 1 gazetteer.

Idempotent: safe to run repeatedly. Companies upsert on slug, locations on
(company, label), jobs on fingerprint.

    make seed
    # or
    uv run python -m hiringmap.scripts.seed
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass, field, replace

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Executable

from hiringmap.config import get_settings
from hiringmap.db import create_engine, create_session_factory
from hiringmap.enums import (
    CompanySizeBucket,
    Domain,
    EmploymentType,
    GeocodeConfidence,
    JobSource,
    JobStatus,
    SalaryPeriod,
    WorkMode,
)
from hiringmap.fingerprint import job_fingerprint, normalize_title
from hiringmap.logging import configure_logging, get_logger
from hiringmap.models import Company, CompanyLocation, Job, JobSourceLink

log = get_logger(__name__)

APPLY_URL_BASE = "https://example.invalid/careers"


@dataclass(frozen=True)
class SeedLocation:
    label: str
    locality: str
    city: str
    state: str
    lat: float
    lng: float
    pincode: str | None = None
    is_hq: bool = False


@dataclass(frozen=True)
class SeedJob:
    title: str
    domain: Domain
    location_label: str | None  # None => remote
    experience: tuple[int, int] | None = None
    work_mode: WorkMode = WorkMode.ONSITE
    employment_type: EmploymentType = EmploymentType.FULL_TIME
    salary: tuple[int, int] | None = None
    posted_days_ago: int = 5


@dataclass(frozen=True)
class SeedCompany:
    name: str
    slug: str
    industry: str
    size_bucket: CompanySizeBucket
    locations: list[SeedLocation]
    jobs: list[SeedJob] = field(default_factory=list)


# Real tech-hub centroids. Reused by the Phase 1 gazetteer as the snap targets
# for city-confidence geocodes.
BLR_WHITEFIELD = SeedLocation(
    "Bengaluru, Whitefield", "Whitefield", "Bengaluru", "Karnataka", 12.9698, 77.7500, "560066"
)
BLR_KORAMANGALA = SeedLocation(
    "Bengaluru, Koramangala", "Koramangala", "Bengaluru", "Karnataka", 12.9352, 77.6245, "560034"
)
BLR_ECITY = SeedLocation(
    "Bengaluru, Electronic City",
    "Electronic City",
    "Bengaluru",
    "Karnataka",
    12.8452,
    77.6602,
    "560100",
)
HYD_HITEC = SeedLocation(
    "Hyderabad, HITEC City", "HITEC City", "Hyderabad", "Telangana", 17.4435, 78.3772, "500081"
)
HYD_GACHIBOWLI = SeedLocation(
    "Hyderabad, Gachibowli", "Gachibowli", "Hyderabad", "Telangana", 17.4401, 78.3489, "500032"
)
PUN_HINJEWADI = SeedLocation(
    "Pune, Hinjewadi", "Hinjewadi", "Pune", "Maharashtra", 18.5913, 73.7389, "411057"
)
PUN_MAGARPATTA = SeedLocation(
    "Pune, Magarpatta", "Magarpatta", "Pune", "Maharashtra", 18.5158, 73.9280, "411013"
)
MUM_BKC = SeedLocation(
    "Mumbai, BKC", "Bandra Kurla Complex", "Mumbai", "Maharashtra", 19.0662, 72.8688, "400051"
)
MUM_POWAI = SeedLocation(
    "Mumbai, Powai", "Powai", "Mumbai", "Maharashtra", 19.1176, 72.9060, "400076"
)
GGN_CYBERCITY = SeedLocation(
    "Gurugram, Cyber City", "DLF Cyber City", "Gurugram", "Haryana", 28.4949, 77.0886, "122002"
)
GGN_UDYOGVIHAR = SeedLocation(
    "Gurugram, Udyog Vihar", "Udyog Vihar", "Gurugram", "Haryana", 28.5021, 77.0855, "122016"
)
NOI_SEC62 = SeedLocation(
    "Noida, Sector 62", "Sector 62", "Noida", "Uttar Pradesh", 28.6274, 77.3719, "201309"
)
CHN_OMR = SeedLocation(
    "Chennai, OMR", "Old Mahabalipuram Road", "Chennai", "Tamil Nadu", 12.8996, 80.2209, "600119"
)
KOL_SALTLAKE = SeedLocation(
    "Kolkata, Salt Lake Sector V",
    "Salt Lake Sector V",
    "Kolkata",
    "West Bengal",
    22.5760,
    88.4310,
    "700091",
)

SEED_COMPANIES: list[SeedCompany] = [
    SeedCompany(
        name="Peregrine Payments",
        slug="peregrine-payments",
        industry="Fintech",
        size_bucket=CompanySizeBucket.S501_1000,
        locations=[
            replace(BLR_KORAMANGALA, is_hq=True),
            MUM_BKC,
            GGN_CYBERCITY,
        ],
        jobs=[
            SeedJob(
                "Senior Backend Engineer",
                Domain.ENGINEERING,
                "Bengaluru, Koramangala",
                (5, 9),
                WorkMode.HYBRID,
                salary=(4000000, 6500000),
            ),
            SeedJob(
                "Staff Site Reliability Engineer",
                Domain.ENGINEERING,
                "Bengaluru, Koramangala",
                (8, 12),
                WorkMode.HYBRID,
            ),
            SeedJob("Android Engineer II", Domain.ENGINEERING, "Bengaluru, Koramangala", (3, 6)),
            SeedJob(
                "Data Scientist, Risk",
                Domain.DATA_AI,
                "Bengaluru, Koramangala",
                (4, 7),
                WorkMode.HYBRID,
            ),
            SeedJob("Machine Learning Engineer, Fraud", Domain.DATA_AI, "Mumbai, BKC", (3, 6)),
            SeedJob("Product Manager, Merchant Platform", Domain.PRODUCT, "Mumbai, BKC", (6, 10)),
            SeedJob("Enterprise Account Executive", Domain.SALES, "Gurugram, Cyber City", (5, 9)),
            SeedJob("Compliance Analyst", Domain.LEGAL, "Mumbai, BKC", (2, 5), posted_days_ago=21),
            SeedJob("Staff Product Designer", Domain.DESIGN, None, (7, 11), WorkMode.REMOTE),
        ],
    ),
    SeedCompany(
        name="Tessellate Analytics",
        slug="tessellate-analytics",
        industry="Data Infrastructure",
        size_bucket=CompanySizeBucket.S201_500,
        locations=[replace(HYD_HITEC, is_hq=True), BLR_WHITEFIELD],
        jobs=[
            SeedJob("Data Platform Engineer", Domain.DATA_AI, "Hyderabad, HITEC City", (4, 8)),
            SeedJob(
                "Analytics Engineer",
                Domain.DATA_AI,
                "Hyderabad, HITEC City",
                (2, 5),
                WorkMode.HYBRID,
            ),
            SeedJob(
                "Senior Research Scientist, LLM Systems",
                Domain.RESEARCH,
                "Bengaluru, Whitefield",
                (6, 12),
            ),
            SeedJob(
                "Distributed Systems Engineer", Domain.ENGINEERING, "Bengaluru, Whitefield", (5, 10)
            ),
            SeedJob(
                "Technical Writer",
                Domain.MARKETING,
                None,
                (3, 7),
                WorkMode.REMOTE,
                posted_days_ago=40,
            ),
            SeedJob(
                "Solutions Architect",
                Domain.SUPPORT,
                "Hyderabad, HITEC City",
                (6, 10),
                WorkMode.HYBRID,
            ),
        ],
    ),
    SeedCompany(
        name="Kalpavriksha Health",
        slug="kalpavriksha-health",
        industry="Healthtech",
        size_bucket=CompanySizeBucket.S51_200,
        locations=[replace(PUN_MAGARPATTA, is_hq=True), CHN_OMR],
        jobs=[
            SeedJob("Full Stack Engineer", Domain.ENGINEERING, "Pune, Magarpatta", (2, 5)),
            SeedJob("Clinical Data Analyst", Domain.DATA_AI, "Pune, Magarpatta", (1, 4)),
            SeedJob(
                "Regional Sales Manager, South",
                Domain.SALES,
                "Chennai, OMR",
                (7, 12),
                WorkMode.HYBRID,
            ),
            SeedJob("Customer Success Associate", Domain.SUPPORT, "Chennai, OMR", (0, 2)),
            SeedJob(
                "Finance Controller",
                Domain.FINANCE,
                "Pune, Magarpatta",
                (8, 14),
                posted_days_ago=33,
            ),
        ],
    ),
    SeedCompany(
        name="Northwind Logistics Cloud",
        slug="northwind-logistics-cloud",
        industry="Supply Chain SaaS",
        size_bucket=CompanySizeBucket.S1001_5000,
        locations=[
            replace(GGN_UDYOGVIHAR, is_hq=True),
            NOI_SEC62,
            PUN_HINJEWADI,
            BLR_ECITY,
        ],
        jobs=[
            SeedJob(
                "Principal Engineer, Routing", Domain.ENGINEERING, "Gurugram, Udyog Vihar", (10, 16)
            ),
            SeedJob("Backend Engineer, Fleet", Domain.ENGINEERING, "Noida, Sector 62", (2, 5)),
            SeedJob("QA Automation Engineer", Domain.ENGINEERING, "Pune, Hinjewadi", (3, 6)),
            SeedJob(
                "Embedded Systems Engineer",
                Domain.ENGINEERING,
                "Bengaluru, Electronic City",
                (4, 8),
            ),
            SeedJob(
                "Operations Program Manager",
                Domain.OPERATIONS,
                "Gurugram, Udyog Vihar",
                (5, 9),
                WorkMode.HYBRID,
            ),
            SeedJob("Talent Acquisition Partner", Domain.HR, "Noida, Sector 62", (3, 7)),
            SeedJob(
                "Growth Marketing Manager",
                Domain.MARKETING,
                "Gurugram, Udyog Vihar",
                (4, 8),
                WorkMode.HYBRID,
            ),
            SeedJob("Senior Product Designer", Domain.DESIGN, "Bengaluru, Electronic City", (5, 9)),
        ],
    ),
    SeedCompany(
        name="Indigo Ledger Systems",
        slug="indigo-ledger-systems",
        industry="Enterprise Software",
        size_bucket=CompanySizeBucket.S5001_10000,
        locations=[
            replace(MUM_POWAI, is_hq=True),
            KOL_SALTLAKE,
            HYD_GACHIBOWLI,
        ],
        jobs=[
            SeedJob("Java Backend Engineer", Domain.ENGINEERING, "Mumbai, Powai", (3, 7)),
            SeedJob(
                "Platform Engineer, Kubernetes",
                Domain.ENGINEERING,
                "Hyderabad, Gachibowli",
                (5, 9),
                WorkMode.HYBRID,
            ),
            SeedJob("Business Analyst", Domain.OPERATIONS, "Kolkata, Salt Lake Sector V", (2, 5)),
            SeedJob(
                "Treasury Analyst", Domain.FINANCE, "Mumbai, Powai", (3, 6), posted_days_ago=28
            ),
            SeedJob(
                "Information Security Engineer", Domain.ENGINEERING, "Hyderabad, Gachibowli", (4, 8)
            ),
            SeedJob(
                "Legal Counsel, Contracts",
                Domain.LEGAL,
                "Mumbai, Powai",
                (6, 10),
                posted_days_ago=45,
            ),
        ],
    ),
    SeedCompany(
        name="Sundial Commerce",
        slug="sundial-commerce",
        industry="E-commerce",
        size_bucket=CompanySizeBucket.S201_500,
        locations=[replace(BLR_WHITEFIELD, is_hq=True), MUM_BKC],
        jobs=[
            SeedJob(
                "Frontend Engineer, Storefront", Domain.ENGINEERING, "Bengaluru, Whitefield", (2, 5)
            ),
            SeedJob(
                "Senior Data Engineer",
                Domain.DATA_AI,
                "Bengaluru, Whitefield",
                (5, 8),
                WorkMode.HYBRID,
            ),
            SeedJob("Category Manager, Apparel", Domain.OPERATIONS, "Mumbai, BKC", (4, 7)),
            SeedJob("Performance Marketing Lead", Domain.MARKETING, "Mumbai, BKC", (6, 10)),
            SeedJob("UX Researcher", Domain.DESIGN, None, (3, 6), WorkMode.REMOTE),
        ],
    ),
    SeedCompany(
        name="Kaveri Semiconductor Labs",
        slug="kaveri-semiconductor-labs",
        industry="Semiconductors",
        size_bucket=CompanySizeBucket.S1001_5000,
        locations=[replace(BLR_ECITY, is_hq=True), HYD_GACHIBOWLI, CHN_OMR],
        jobs=[
            SeedJob(
                "Physical Design Engineer", Domain.ENGINEERING, "Bengaluru, Electronic City", (4, 9)
            ),
            SeedJob("Verification Engineer", Domain.ENGINEERING, "Hyderabad, Gachibowli", (2, 6)),
            SeedJob(
                "Research Engineer, Silicon Photonics",
                Domain.RESEARCH,
                "Bengaluru, Electronic City",
                (7, 12),
            ),
            SeedJob("Supply Chain Analyst", Domain.OPERATIONS, "Chennai, OMR", (3, 6)),
        ],
    ),
    SeedCompany(
        name="Vector Learning",
        slug="vector-learning",
        industry="Edtech",
        size_bucket=CompanySizeBucket.S51_200,
        locations=[replace(NOI_SEC62, is_hq=True)],
        jobs=[
            SeedJob(
                "Software Engineer Intern",
                Domain.ENGINEERING,
                "Noida, Sector 62",
                (0, 1),
                employment_type=EmploymentType.INTERNSHIP,
            ),
            SeedJob("Curriculum Designer", Domain.DESIGN, "Noida, Sector 62", (2, 5)),
            SeedJob("Inside Sales Executive", Domain.SALES, "Noida, Sector 62", (1, 3)),
            SeedJob("Backend Engineer", Domain.ENGINEERING, None, (3, 6), WorkMode.REMOTE),
        ],
    ),
    SeedCompany(
        name="Marigold Energy Grid",
        slug="marigold-energy-grid",
        industry="Cleantech",
        size_bucket=CompanySizeBucket.S51_200,
        locations=[replace(PUN_HINJEWADI, is_hq=True), GGN_CYBERCITY],
        jobs=[
            SeedJob("IoT Firmware Engineer", Domain.ENGINEERING, "Pune, Hinjewadi", (3, 7)),
            SeedJob("Grid Data Analyst", Domain.DATA_AI, "Pune, Hinjewadi", (2, 5)),
            SeedJob(
                "Policy and Regulatory Manager",
                Domain.LEGAL,
                "Gurugram, Cyber City",
                (6, 11),
                posted_days_ago=18,
            ),
            SeedJob("Field Operations Lead", Domain.OPERATIONS, "Gurugram, Cyber City", (4, 8)),
        ],
    ),
    SeedCompany(
        name="Bharat Cargo Robotics",
        slug="bharat-cargo-robotics",
        industry="Robotics",
        size_bucket=CompanySizeBucket.S11_50,
        locations=[replace(CHN_OMR, is_hq=True), BLR_WHITEFIELD],
        jobs=[
            SeedJob("Robotics Perception Engineer", Domain.DATA_AI, "Chennai, OMR", (3, 7)),
            SeedJob("Mechanical Design Engineer", Domain.ENGINEERING, "Chennai, OMR", (2, 6)),
            SeedJob("Controls Engineer", Domain.ENGINEERING, "Bengaluru, Whitefield", (4, 8)),
            SeedJob("Founding Account Executive", Domain.SALES, "Bengaluru, Whitefield", (5, 10)),
        ],
    ),
]


async def _upsert_company(session: AsyncSession, spec: SeedCompany) -> int:
    stmt = (
        insert(Company)
        .values(
            name=spec.name,
            slug=spec.slug,
            website=f"https://{spec.slug}.example.invalid",
            careers_url=f"https://{spec.slug}.example.invalid/careers",
            industry=spec.industry,
            size_bucket=spec.size_bucket,
        )
        .on_conflict_do_update(
            index_elements=["slug"],
            set_={
                "name": spec.name,
                "industry": spec.industry,
                "size_bucket": spec.size_bucket,
                "updated_at": sa.func.now(),
            },
        )
        .returning(Company.id)
    )
    return (await session.execute(stmt)).scalar_one()


async def _upsert_location(
    session: AsyncSession, company_id: int, spec: SeedLocation
) -> tuple[str, int]:
    existing = (
        await session.execute(
            sa.select(CompanyLocation.id).where(
                CompanyLocation.company_id == company_id,
                CompanyLocation.label == spec.label,
            )
        )
    ).scalar_one_or_none()

    point = sa.func.ST_GeogFromText(f"SRID=4326;POINT({spec.lng} {spec.lat})")
    values = {
        "company_id": company_id,
        "label": spec.label,
        "address_raw": f"{spec.locality}, {spec.city}, {spec.state}",
        "locality": spec.locality,
        "city": spec.city,
        "city_normalized": spec.city,
        "state": spec.state,
        "pincode": spec.pincode,
        "geom": point,
        "geocode_confidence": GeocodeConfidence.LOCALITY,
        "geocode_source": "seed_gazetteer",
        "is_hq": spec.is_hq,
    }

    if existing is not None:
        await session.execute(
            sa.update(CompanyLocation).where(CompanyLocation.id == existing).values(**values)
        )
        return spec.label, existing

    location_id = (
        await session.execute(
            sa.insert(CompanyLocation).values(**values).returning(CompanyLocation.id)
        )
    ).scalar_one()
    return spec.label, location_id


async def _upsert_job(
    session: AsyncSession,
    company: SeedCompany,
    company_id: int,
    location_ids: dict[str, int],
    spec: SeedJob,
) -> bool:
    location_id = location_ids.get(spec.location_label) if spec.location_label else None
    city = spec.location_label.split(",")[0].strip() if spec.location_label else None
    fingerprint = job_fingerprint(company.name, spec.title, city)
    posted_at = dt.datetime.now(dt.UTC) - dt.timedelta(days=spec.posted_days_ago)
    settings = get_settings()

    stmt: Executable = (
        insert(Job)
        .values(
            company_id=company_id,
            location_id=location_id,
            title=spec.title,
            title_normalized=normalize_title(spec.title),
            domain=spec.domain,
            employment_type=spec.employment_type,
            experience_min_years=spec.experience[0] if spec.experience else None,
            experience_max_years=spec.experience[1] if spec.experience else None,
            work_mode=spec.work_mode,
            salary_min=spec.salary[0] if spec.salary else None,
            salary_max=spec.salary[1] if spec.salary else None,
            salary_currency="INR" if spec.salary else None,
            salary_period=SalaryPeriod.YEAR if spec.salary else None,
            description_snippet=(
                f"Seed fixture for {company.name}. Not a real posting; replace with ingested data."
            ),
            apply_url=f"{APPLY_URL_BASE}/{company.slug}/{normalize_title(spec.title).replace(' ', '-')}",
            canonical_source=JobSource.SEED,
            source_job_id=None,
            fingerprint=fingerprint,
            posted_at=posted_at,
            expires_at=posted_at + dt.timedelta(days=settings.job_hard_ttl_days),
            status=JobStatus.ACTIVE,
        )
        .on_conflict_do_update(
            index_elements=["fingerprint"],
            set_={
                "last_seen_at": sa.func.now(),
                "updated_at": sa.func.now(),
                "status": JobStatus.ACTIVE,
            },
        )
        # xmax is zero on a freshly inserted row and non-zero on one that was
        # updated by the conflict clause. Cheapest way to tell new from seen.
        .returning(Job.id, sa.literal_column("xmax = 0").label("inserted"))
    )
    job_id, inserted = (await session.execute(stmt)).one()

    await session.execute(
        insert(JobSourceLink)
        .values(
            job_id=job_id,
            source=JobSource.SEED,
            source_url=f"{APPLY_URL_BASE}/{company.slug}",
            source_job_id=None,
        )
        .on_conflict_do_nothing(
            index_elements=["job_id", "source", sa.text("coalesce(source_job_id, '')")]
        )
    )
    return bool(inserted)


async def seed(session: AsyncSession) -> dict[str, int]:
    counts = {"companies": 0, "locations": 0, "jobs": 0, "jobs_new": 0}

    for spec in SEED_COMPANIES:
        company_id = await _upsert_company(session, spec)
        counts["companies"] += 1

        location_ids: dict[str, int] = {}
        for location_spec in spec.locations:
            label, location_id = await _upsert_location(session, company_id, location_spec)
            location_ids[label] = location_id
            counts["locations"] += 1

        for job_spec in spec.jobs:
            inserted = await _upsert_job(session, spec, company_id, location_ids, job_spec)
            counts["jobs"] += 1
            counts["jobs_new"] += int(inserted)

        log.info(
            "seed.company",
            company=spec.slug,
            locations=len(spec.locations),
            jobs=len(spec.jobs),
        )

    await session.commit()
    return counts


async def main() -> None:
    configure_logging()
    engine = create_engine()
    factory = create_session_factory(engine)
    try:
        async with factory() as session:
            counts = await seed(session)
        log.info("seed.done", **counts)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
