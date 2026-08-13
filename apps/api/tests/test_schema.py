"""The database has opinions. These tests prove it enforces them.

Constraints that only exist in application code get bypassed the first time
someone writes a bulk upsert. Everything asserted here is enforced by Postgres.
"""

from __future__ import annotations

import datetime as dt

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.enums import Domain, GeocodeConfidence, JobSource, WorkMode
from hiringmap.fingerprint import job_fingerprint
from hiringmap.models import Company, CompanyLocation, Job, JobSourceLink


async def _company(session: AsyncSession, slug: str = "acme") -> Company:
    company = Company(name="Acme Technologies", slug=slug)
    session.add(company)
    await session.flush()
    return company


async def _location(session: AsyncSession, company: Company) -> CompanyLocation:
    location = CompanyLocation(
        company_id=company.id,
        label="Bengaluru, Whitefield",
        city="Bengaluru",
        city_normalized="Bengaluru",
        state="Karnataka",
        geom="SRID=4326;POINT(77.75 12.9698)",
        geocode_confidence=GeocodeConfidence.LOCALITY,
    )
    session.add(location)
    await session.flush()
    return location


def _job(company: Company, location: CompanyLocation | None, **overrides: object) -> Job:
    defaults: dict[str, object] = {
        "company_id": company.id,
        "location_id": location.id if location else None,
        "title": "Senior Backend Engineer",
        "title_normalized": "senior backend engineer",
        "domain": Domain.ENGINEERING,
        "work_mode": WorkMode.ONSITE,
        "apply_url": "https://example.invalid/jobs/1",
        "canonical_source": JobSource.GREENHOUSE,
        "fingerprint": job_fingerprint("Acme Technologies", "Senior Backend Engineer", "Bengaluru"),
    }
    defaults.update(overrides)
    return Job(**defaults)


async def test_company_slug_is_unique(session: AsyncSession) -> None:
    await _company(session, "acme")
    session.add(Company(name="Acme Again", slug="acme"))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_fingerprint_is_unique(session: AsyncSession) -> None:
    company = await _company(session)
    location = await _location(session, company)
    session.add(_job(company, location))
    await session.flush()

    session.add(_job(company, location, apply_url="https://elsewhere.invalid/jobs/9"))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_snippet_longer_than_500_chars_is_rejected(session: AsyncSession) -> None:
    """The brief's cap on retained source text, enforced by the column."""
    company = await _company(session)
    location = await _location(session, company)
    session.add(_job(company, location, description_snippet="x" * 501))
    with pytest.raises(DBAPIError):
        await session.flush()


async def test_snippet_of_exactly_500_chars_is_allowed(session: AsyncSession) -> None:
    company = await _company(session)
    location = await _location(session, company)
    session.add(_job(company, location, description_snippet="x" * 500))
    await session.flush()


async def test_inverted_salary_range_is_rejected(session: AsyncSession) -> None:
    company = await _company(session)
    location = await _location(session, company)
    session.add(_job(company, location, salary_min=5_000_000, salary_max=1_000_000))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_inverted_experience_range_is_rejected(session: AsyncSession) -> None:
    company = await _company(session)
    location = await _location(session, company)
    session.add(_job(company, location, experience_min_years=9, experience_max_years=2))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_onsite_job_without_a_location_is_rejected(session: AsyncSession) -> None:
    """An onsite job with no pin silently vanishes from the map. Catch it here."""
    company = await _company(session)
    session.add(_job(company, None, work_mode=WorkMode.ONSITE))
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_remote_job_without_a_location_is_allowed(session: AsyncSession) -> None:
    company = await _company(session)
    session.add(_job(company, None, work_mode=WorkMode.REMOTE))
    await session.flush()


async def test_deleting_a_company_removes_its_jobs(session: AsyncSession) -> None:
    company = await _company(session)
    location = await _location(session, company)
    session.add(_job(company, location))
    await session.flush()

    await session.execute(sa.delete(Company).where(Company.id == company.id))
    remaining = (await session.execute(sa.select(sa.func.count()).select_from(Job))).scalar_one()
    assert remaining == 0


async def test_one_source_cannot_claim_a_job_twice(session: AsyncSession) -> None:
    company = await _company(session)
    location = await _location(session, company)
    job = _job(company, location)
    session.add(job)
    await session.flush()

    session.add(
        JobSourceLink(job_id=job.id, source=JobSource.GREENHOUSE, source_url="https://a.invalid")
    )
    await session.flush()
    session.add(
        JobSourceLink(job_id=job.id, source=JobSource.GREENHOUSE, source_url="https://b.invalid")
    )
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_two_sources_can_claim_the_same_job(session: AsyncSession) -> None:
    company = await _company(session)
    location = await _location(session, company)
    job = _job(company, location)
    session.add(job)
    await session.flush()

    session.add_all(
        [
            JobSourceLink(
                job_id=job.id, source=JobSource.GREENHOUSE, source_url="https://a.invalid"
            ),
            JobSourceLink(job_id=job.id, source=JobSource.ADZUNA, source_url="https://b.invalid"),
        ]
    )
    await session.flush()


async def test_geography_column_answers_distance_queries(session: AsyncSession) -> None:
    """The bbox query in Phase 2 depends on this working."""
    company = await _company(session)
    await _location(session, company)

    # ~1.3km from Whitefield.
    nearby = sa.func.ST_GeogFromText("SRID=4326;POINT(77.76 12.9698)")
    distance = (
        await session.execute(sa.select(sa.func.ST_Distance(CompanyLocation.geom, nearby)).limit(1))
    ).scalar_one()
    assert 500 < distance < 2000


async def test_trigram_search_finds_a_company_by_partial_name(session: AsyncSession) -> None:
    await _company(session)
    match = (
        await session.execute(sa.select(Company.name).where(Company.name.op("%")("Acme Tech")))
    ).scalar_one_or_none()
    assert match == "Acme Technologies"


async def test_timestamps_are_timezone_aware(session: AsyncSession) -> None:
    company = await _company(session)
    await session.refresh(company)
    assert company.created_at.tzinfo is not None
    assert company.created_at <= dt.datetime.now(dt.UTC)
