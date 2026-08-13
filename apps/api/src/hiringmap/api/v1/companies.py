"""Company detail: the drawer, and the SEO page behind it."""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from geoalchemy2 import Geometry
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.api.filters import FilterDep, JobFilters
from hiringmap.api.schemas import (
    CompanyDetail,
    CompanyLocationSummary,
    DomainGroup,
    JobSummary,
)
from hiringmap.db import get_session
from hiringmap.enums import Domain, GeocodeConfidence, JobStatus, WorkMode
from hiringmap.models import Company, CompanyLocation, Job
from hiringmap.rate_limit import limiter

router = APIRouter(tags=["companies"])

POINT = sa.cast(CompanyLocation.geom, Geometry)


def apply_path(job_id: int) -> str:
    return f"/api/v1/jobs/{job_id}/apply"


def to_job_summary(job: Job, location_label: str | None) -> JobSummary:
    return JobSummary(
        id=job.id,
        title=job.title,
        domain=job.domain,
        sub_domain=job.sub_domain,
        work_mode=job.work_mode,
        employment_type=job.employment_type,
        experience_min_years=job.experience_min_years,
        experience_max_years=job.experience_max_years,
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        salary_period=job.salary_period,
        posted_at=job.posted_at,
        location_label=location_label,
        apply_path=apply_path(job.id),
    )


@router.get("/companies/{slug}", response_model=CompanyDetail)
@limiter.limit("120/minute")
async def company_detail(
    request: Request,
    response: Response,
    slug: str,
    filters: FilterDep,
    session: Annotated[AsyncSession, Depends(get_session)],
    location_id: Annotated[int | None, Query(description="Restrict roles to one office")] = None,
) -> CompanyDetail:
    company = (
        await session.execute(sa.select(Company).where(Company.slug == slug))
    ).scalar_one_or_none()
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Company not found")

    locations = await _locations(session, company.id, filters)
    selected = next((loc for loc in locations if loc.id == location_id), None)
    if location_id is not None and selected is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, detail="That location does not belong to this company"
        )

    conditions = [Job.company_id == company.id, *filters.conditions()]
    if location_id is not None:
        conditions.append(Job.location_id == location_id)

    rows = (
        await session.execute(
            sa.select(Job, CompanyLocation.label)
            .select_from(Job)
            .join(Company, Company.id == Job.company_id)
            .outerjoin(CompanyLocation, CompanyLocation.id == Job.location_id)
            .where(*conditions)
            .order_by(Job.domain, sa.desc(sa.func.coalesce(Job.posted_at, Job.first_seen_at)))
        )
    ).all()

    grouped: dict[Domain, list[JobSummary]] = {}
    remote: list[JobSummary] = []
    for job, label in rows:
        summary = to_job_summary(job, label)
        # Remote roles have no pin, so they get their own section rather than
        # being invisible on a map-first page.
        if job.location_id is None and job.work_mode is WorkMode.REMOTE:
            remote.append(summary)
        grouped.setdefault(job.domain, []).append(summary)

    groups = [
        DomainGroup(domain=domain, count=len(jobs), jobs=jobs)
        for domain, jobs in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0].value))
    ]

    return CompanyDetail(
        slug=company.slug,
        name=company.name,
        website=company.website,
        careers_url=company.careers_url,
        logo_url=company.logo_url,
        industry=company.industry,
        size_bucket=company.size_bucket,
        linkedin_url=company.linkedin_url,
        total_open_jobs=len(rows),
        locations=locations,
        selected_location=selected,
        groups=groups,
        remote_jobs=remote,
    )


async def _locations(
    session: AsyncSession, company_id: int, filters: JobFilters
) -> list[CompanyLocationSummary]:
    """Offices with at least one matching open role.

    Counted with the caller's filters applied, so a company showing "3 roles"
    in the drawer does not list an office with none.
    """
    statement = (
        sa.select(
            CompanyLocation.id,
            CompanyLocation.label,
            CompanyLocation.city_normalized,
            CompanyLocation.state,
            sa.func.ST_Y(POINT),
            sa.func.ST_X(POINT),
            CompanyLocation.geocode_confidence,
            sa.func.count(Job.id),
        )
        .select_from(CompanyLocation)
        .join(Company, Company.id == CompanyLocation.company_id)
        .outerjoin(
            Job,
            sa.and_(
                Job.location_id == CompanyLocation.id,
                Job.status == JobStatus.ACTIVE,
                *filters.conditions(),
            ),
        )
        .where(CompanyLocation.company_id == company_id)
        .group_by(
            CompanyLocation.id,
            CompanyLocation.label,
            CompanyLocation.city_normalized,
            CompanyLocation.state,
            CompanyLocation.geom,
            CompanyLocation.geocode_confidence,
        )
        .order_by(sa.desc(sa.func.count(Job.id)), CompanyLocation.label)
    )
    return [
        CompanyLocationSummary(
            id=int(row[0]),
            label=row[1],
            city=row[2],
            state=row[3],
            lat=float(row[4]),
            lng=float(row[5]),
            geocode_confidence=GeocodeConfidence(row[6]),
            open_jobs=int(row[7]),
        )
        for row in (await session.execute(statement)).all()
        if row[4] is not None and row[5] is not None
    ]
