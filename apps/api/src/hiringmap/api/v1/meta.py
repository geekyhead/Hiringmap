"""Filter facets and place search.

Place search is served from the shipped gazetteer rather than a geocoding API:
the searchable universe is the set of places we actually have jobs in, so a
network call would be both slower and less relevant.
"""

from __future__ import annotations

from typing import Annotated

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Query, Request, Response
from geoalchemy2 import Geometry
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.api.cache import cached_json, store_json
from hiringmap.api.schemas import (
    CityFacet,
    DomainFacet,
    FiltersMeta,
    PlaceSuggestion,
    RoleSuggestion,
)
from hiringmap.config import get_settings
from hiringmap.db import get_redis, get_session
from hiringmap.enums import Domain, JobStatus
from hiringmap.fingerprint import normalize
from hiringmap.ingest.geocode.gazetteer import get_gazetteer
from hiringmap.models import Company, CompanyLocation, Job
from hiringmap.rate_limit import limiter

router = APIRouter(tags=["meta"])

POINT = sa.cast(CompanyLocation.geom, Geometry)
FILTERS_CACHE_KEY = "hm:meta:filters:v1"
FILTERS_TTL_SECONDS = 300

DOMAIN_LABELS: dict[Domain, str] = {
    Domain.ENGINEERING: "Engineering",
    Domain.DATA_AI: "Data & AI",
    Domain.PRODUCT: "Product",
    Domain.DESIGN: "Design",
    Domain.SALES: "Sales",
    Domain.MARKETING: "Marketing",
    Domain.FINANCE: "Finance",
    Domain.HR: "HR",
    Domain.OPERATIONS: "Operations",
    Domain.LEGAL: "Legal",
    Domain.SUPPORT: "Support",
    Domain.RESEARCH: "Research",
    Domain.OTHER: "Other",
}


@router.get("/meta/filters", response_model=FiltersMeta)
@limiter.limit("60/minute")
async def filters_meta(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> FiltersMeta:
    cached = await cached_json(redis, FILTERS_CACHE_KEY)
    if cached is not None:
        return FiltersMeta.model_validate(cached)

    active = Job.status == JobStatus.ACTIVE

    domain_rows = (
        await session.execute(
            sa.select(Job.domain, sa.func.count()).where(active).group_by(Job.domain)
        )
    ).all()
    domains = sorted(
        (
            DomainFacet(
                domain=Domain(domain), label=DOMAIN_LABELS[Domain(domain)], count=int(count)
            )
            for domain, count in domain_rows
        ),
        key=lambda facet: -facet.count,
    )

    city_rows = (
        await session.execute(
            sa.select(
                CompanyLocation.city_normalized,
                sa.func.max(CompanyLocation.state),
                sa.func.avg(sa.func.ST_Y(POINT)),
                sa.func.avg(sa.func.ST_X(POINT)),
                sa.func.count(sa.distinct(Company.id)),
                sa.func.count(Job.id),
            )
            .select_from(Job)
            .join(Company, Company.id == Job.company_id)
            .join(CompanyLocation, CompanyLocation.id == Job.location_id)
            .where(active, CompanyLocation.city_normalized.is_not(None))
            .group_by(CompanyLocation.city_normalized)
            .order_by(sa.desc(sa.func.count(Job.id)))
        )
    ).all()
    cities = [
        CityFacet(
            city=str(city),
            state=state,
            lat=float(lat),
            lng=float(lng),
            companies=int(companies),
            jobs=int(jobs),
        )
        for city, state, lat, lng, companies, jobs in city_rows
        if lat is not None and lng is not None
    ]

    work_mode_rows = (
        await session.execute(
            sa.select(Job.work_mode, sa.func.count())
            .where(active, Job.work_mode.is_not(None))
            .group_by(Job.work_mode)
        )
    ).all()

    totals = (
        await session.execute(
            sa.select(
                sa.func.count(Job.id),
                sa.func.count(sa.distinct(Job.company_id)),
            ).where(active)
        )
    ).one()

    meta = FiltersMeta(
        domains=domains,
        cities=cities,
        work_modes={str(mode): int(count) for mode, count in work_mode_rows},
        total_jobs=int(totals[0] or 0),
        total_companies=int(totals[1] or 0),
        default_posted_within_days=get_settings().job_default_max_age_days,
    )
    await store_json(redis, FILTERS_CACHE_KEY, meta.model_dump(mode="json"), FILTERS_TTL_SECONDS)
    return meta


@router.get("/search/roles", response_model=list[RoleSuggestion])
@limiter.limit("120/minute")
async def search_roles(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    q: Annotated[str, Query(min_length=2, max_length=80)],
    limit: Annotated[int, Query(ge=1, le=25)] = 8,
) -> list[RoleSuggestion]:
    """Job titles matching the query, most openings first.

    The filter chips only cover the 13 domains. Most of what people actually
    search for -- "devops", "flutter", "chartered accountant" -- is a title,
    and until now the search box could only find places.

    Grouped on the normalized title so "Sr. Backend Engineer" and "Senior
    Backend Engineer" are one suggestion rather than two, and matched with
    ILIKE against the trigram index on ``jobs.title``.
    """
    needle = q.strip()
    if not needle:
        return []

    pattern = f"%{needle}%"
    rows = (
        await session.execute(
            sa.select(
                sa.func.min(Job.title).label("title"),
                sa.func.count(Job.id).label("open_jobs"),
                sa.func.mode().within_group(Job.domain).label("domain"),
            )
            .where(
                Job.status == JobStatus.ACTIVE,
                sa.or_(Job.title.ilike(pattern), Job.title_normalized.ilike(pattern)),
            )
            .group_by(Job.title_normalized)
            .order_by(sa.desc("open_jobs"))
            .limit(limit)
        )
    ).all()

    return [
        RoleSuggestion(title=row.title, open_jobs=int(row.open_jobs), domain=row.domain)
        for row in rows
    ]


@router.get("/search/places", response_model=list[PlaceSuggestion])
@limiter.limit("120/minute")
async def search_places(
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    q: Annotated[str, Query(min_length=1, max_length=80)],
    limit: Annotated[int, Query(ge=1, le=25)] = 8,
) -> list[PlaceSuggestion]:
    """Match the query against the gazetteer, ranked by how many jobs are there.

    Aliases resolve too, so "Bangalore" and "Bombay" find the right place.
    """
    if not normalize(q):
        return []

    gazetteer = get_gazetteer()
    job_counts = {
        str(city): int(count)
        for city, count in (
            await session.execute(
                sa.select(CompanyLocation.city_normalized, sa.func.count(Job.id))
                .select_from(Job)
                .join(CompanyLocation, CompanyLocation.id == Job.location_id)
                .where(Job.status == JobStatus.ACTIVE)
                .group_by(CompanyLocation.city_normalized)
            )
        ).all()
        if city is not None
    }

    suggestions: list[PlaceSuggestion] = []
    cities, localities = gazetteer.search(q)

    for city in cities:
        suggestions.append(
            PlaceSuggestion(
                name=city.name,
                kind="city",
                city=city.name,
                state=city.state or None,
                lat=city.hub_lat,
                lng=city.hub_lng,
                zoom=11,
                open_jobs=job_counts.get(city.name, 0),
            )
        )

    for locality in localities:
        suggestions.append(
            PlaceSuggestion(
                name=f"{locality.name}, {locality.city}",
                kind="locality",
                city=locality.city,
                state=None,
                lat=locality.lat,
                lng=locality.lng,
                zoom=13,
                open_jobs=job_counts.get(locality.city, 0),
            )
        )

    # Places we actually have jobs in come first: a search for "Nagpur" should
    # not lead the list with an empty map.
    suggestions.sort(key=lambda place: (-place.open_jobs, len(place.name)))
    return suggestions[:limit]
