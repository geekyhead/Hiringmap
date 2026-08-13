"""Job detail and the apply redirect.

The redirect is the whole reason we never put ``apply_url`` on a client anchor:
routing the click through here is what gives conversion data, and it means a
dead link can be repaired in the database rather than in a deploy.
"""

from __future__ import annotations

import hashlib
from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from geoalchemy2 import Geometry
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.api.schemas import CompanyLocationSummary, CompanySummary, JobDetail
from hiringmap.auth import OptionalUser
from hiringmap.db import get_session
from hiringmap.enums import GeocodeConfidence, JobStatus
from hiringmap.logging import get_logger
from hiringmap.models import ApplyClick, Company, CompanyLocation, Job
from hiringmap.rate_limit import limiter

log = get_logger(__name__)
router = APIRouter(tags=["jobs"])

POINT = sa.cast(CompanyLocation.geom, Geometry)


def hash_user_agent(user_agent: str | None) -> str | None:
    """Hashed, never stored raw. We want bot filtering, not fingerprinting."""
    if not user_agent:
        return None
    return hashlib.sha256(user_agent.encode("utf-8", "ignore")).hexdigest()


@router.get("/jobs/{job_id}", response_model=JobDetail)
@limiter.limit("120/minute")
async def job_detail(
    request: Request,
    response: Response,
    job_id: int,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> JobDetail:
    row = (
        await session.execute(
            sa.select(Job, Company, CompanyLocation)
            .select_from(Job)
            .join(Company, Company.id == Job.company_id)
            .outerjoin(CompanyLocation, CompanyLocation.id == Job.location_id)
            .where(Job.id == job_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")

    job, company, location = row
    coordinates = None
    if location is not None:
        coordinates = (
            await session.execute(
                sa.select(sa.func.ST_Y(POINT), sa.func.ST_X(POINT)).where(
                    CompanyLocation.id == location.id
                )
            )
        ).one_or_none()

    return JobDetail(
        id=job.id,
        title=job.title,
        domain=job.domain,
        sub_domain=job.sub_domain,
        description_snippet=job.description_snippet,
        work_mode=job.work_mode,
        employment_type=job.employment_type,
        experience_min_years=job.experience_min_years,
        experience_max_years=job.experience_max_years,
        salary_min=job.salary_min,
        salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        salary_period=job.salary_period,
        posted_at=job.posted_at,
        canonical_source=job.canonical_source,
        apply_path=f"/api/v1/jobs/{job.id}/apply",
        company=CompanySummary(
            slug=company.slug,
            name=company.name,
            logo_url=company.logo_url,
            industry=company.industry,
            size_bucket=company.size_bucket,
        ),
        location=(
            CompanyLocationSummary(
                id=location.id,
                label=location.label,
                city=location.city_normalized,
                state=location.state,
                lat=float(coordinates[0]),
                lng=float(coordinates[1]),
                geocode_confidence=GeocodeConfidence(location.geocode_confidence),
                open_jobs=0,
            )
            if location is not None and coordinates is not None
            else None
        ),
    )


@router.get(
    "/jobs/{job_id}/apply",
    status_code=status.HTTP_302_FOUND,
    response_class=RedirectResponse,
    responses={302: {"description": "Redirects to the source posting"}},
)
@limiter.limit("60/minute")
async def apply_redirect(
    request: Request,
    job_id: int,
    user_id: OptionalUser,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> RedirectResponse:
    row = (
        await session.execute(
            sa.select(Job.apply_url, Job.status, Company.slug)
            .select_from(Job)
            .join(Company, Company.id == Job.company_id)
            .where(Job.id == job_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")

    apply_url, job_status, company_slug = row
    if job_status == JobStatus.DEAD_LINK:
        raise HTTPException(
            status.HTTP_410_GONE,
            detail="This posting's link is no longer reachable",
        )

    session.add(
        ApplyClick(
            job_id=job_id,
            user_id=user_id,
            referrer=request.headers.get("Referer"),
            user_agent_hash=hash_user_agent(request.headers.get("User-Agent")),
        )
    )
    await session.commit()

    log.info(
        "apply.click",
        job_id=job_id,
        company=company_slug,
        authenticated=user_id is not None,
        expired=job_status != JobStatus.ACTIVE,
    )
    # 302, not 301: the destination changes when a higher-priority source
    # takes over the apply URL, and a cached permanent redirect would strand
    # every future click on the old one.
    return RedirectResponse(url=apply_url, status_code=status.HTTP_302_FOUND)
