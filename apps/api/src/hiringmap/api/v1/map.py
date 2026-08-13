"""The map pins endpoint.

Three levels of detail, chosen by zoom, because a country-wide view of every
individual pin is both slow to produce and unreadable to look at:

  zoom <= 6   state rollups
  zoom 7-10   city rollups
  zoom >= 11  individual company pins, or grid clusters when there are too many

The hard cap is 300 pins per response. Past that the query returns grid cells
instead and sets ``clustered``.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Annotated, Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from geoalchemy2 import Geometry
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from hiringmap.api.cache import bbox_cache_key, cached_json, store_json
from hiringmap.api.filters import FilterDep, JobFilters
from hiringmap.api.schemas import AreaPin, ClusterPin, CompanyPin, MapPinsResponse
from hiringmap.db import get_redis, get_session
from hiringmap.enums import Domain, GeocodeConfidence
from hiringmap.logging import get_logger
from hiringmap.models import Company, CompanyLocation, Job
from hiringmap.rate_limit import limiter

log = get_logger(__name__)
router = APIRouter(tags=["map"])

#: Never send more than this. Beyond it the client cannot render usefully and
#: the payload stops being worth the bytes.
MAX_PINS = 300
STATE_ZOOM_MAX = 6
CITY_ZOOM_MAX = 10
TOP_DOMAINS = 3

#: The geography column as planar geometry. A bbox test and a coordinate
#: readout do not need spheroid maths, and geometry keeps the GIST index usable.
POINT = sa.cast(CompanyLocation.geom, Geometry)
LAT = sa.func.ST_Y(POINT)
LNG = sa.func.ST_X(POINT)


def parse_bbox(
    bbox: Annotated[
        str,
        Query(description="minLng,minLat,maxLng,maxLat", examples=["77.4,12.8,77.8,13.1"]),
    ],
) -> tuple[float, float, float, float]:
    parts = bbox.split(",")
    if len(parts) != 4:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="bbox must be minLng,minLat,maxLng,maxLat",
        )
    try:
        min_lng, min_lat, max_lng, max_lat = (float(part) for part in parts)
    except ValueError:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="bbox values must be numbers"
        ) from None

    if not (-180 <= min_lng <= 180 and -180 <= max_lng <= 180):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="longitude out of range")
    if not (-90 <= min_lat <= 90 and -90 <= max_lat <= 90):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="latitude out of range")
    if min_lng >= max_lng or min_lat >= max_lat:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="bbox min must be below max"
        )
    return min_lng, min_lat, max_lng, max_lat


BboxDep = Annotated[tuple[float, float, float, float], Depends(parse_bbox)]


def bbox_predicate(bbox: tuple[float, float, float, float]) -> ColumnElement[bool]:
    min_lng, min_lat, max_lng, max_lat = bbox
    envelope = sa.func.ST_MakeEnvelope(min_lng, min_lat, max_lng, max_lat, 4326)
    return sa.func.ST_Intersects(POINT, envelope)


def grid_size(bbox: tuple[float, float, float, float]) -> float:
    """Cluster cell size, tied to the viewport rather than the zoom integer.

    Roughly 16 cells across the longer axis, so clusters stay visually
    separated whatever the window size.
    """
    min_lng, min_lat, max_lng, max_lat = bbox
    span = max(max_lng - min_lng, max_lat - min_lat)
    return max(span / 16.0, 0.0005)


def _conditions(
    bbox: tuple[float, float, float, float], filters: JobFilters
) -> list[ColumnElement[bool]]:
    return [bbox_predicate(bbox), *filters.conditions()]


def _joined(statement: Any) -> Any:
    return (
        statement.select_from(Job)
        .join(Company, Company.id == Job.company_id)
        .join(CompanyLocation, CompanyLocation.id == Job.location_id)
    )


@router.get("/map/pins", response_model=MapPinsResponse)
@limiter.limit("120/minute")
async def map_pins(
    request: Request,
    response: Response,
    bbox: BboxDep,
    filters: FilterDep,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
    zoom: Annotated[int, Query(ge=0, le=22)] = 5,
) -> MapPinsResponse:
    key = bbox_cache_key("pins", bbox, zoom, filters.cache_key())
    cached = await cached_json(redis, key)
    if cached is not None:
        return MapPinsResponse.model_validate(cached)

    if zoom <= STATE_ZOOM_MAX:
        payload = await _area_pins(session, bbox, filters, kind="state")
    elif zoom <= CITY_ZOOM_MAX:
        payload = await _area_pins(session, bbox, filters, kind="city")
    else:
        payload = await _company_pins(session, bbox, filters)

    await store_json(redis, key, payload.model_dump(mode="json"))
    return payload


async def _area_pins(
    session: AsyncSession,
    bbox: tuple[float, float, float, float],
    filters: JobFilters,
    *,
    kind: str,
) -> MapPinsResponse:
    grouping = CompanyLocation.state if kind == "state" else CompanyLocation.city_normalized
    statement = (
        _joined(
            sa.select(
                grouping.label("name"),
                sa.func.avg(LAT),
                sa.func.avg(LNG),
                sa.func.count(sa.distinct(Company.id)),
                sa.func.count(Job.id),
            )
        )
        .where(*_conditions(bbox, filters), grouping.is_not(None))
        .group_by(grouping)
        .order_by(sa.desc(sa.func.count(Job.id)))
        .limit(MAX_PINS)
    )
    rows = (await session.execute(statement)).all()

    areas = [
        AreaPin(
            kind="state" if kind == "state" else "city",
            name=str(name),
            lat=float(lat),
            lng=float(lng),
            companies=int(companies),
            jobs=int(jobs),
        )
        for name, lat, lng, companies, jobs in rows
        if lat is not None and lng is not None
    ]
    return MapPinsResponse(
        level="state" if kind == "state" else "city",
        clustered=False,
        total_companies=sum(area.companies for area in areas),
        total_jobs=sum(area.jobs for area in areas),
        pins=list(areas),
    )


async def _company_pins(
    session: AsyncSession,
    bbox: tuple[float, float, float, float],
    filters: JobFilters,
) -> MapPinsResponse:
    conditions = _conditions(bbox, filters)

    totals = (
        await session.execute(
            _joined(
                sa.select(sa.func.count(sa.distinct(Job.location_id)), sa.func.count(Job.id))
            ).where(*conditions)
        )
    ).one()
    distinct_pins, total_jobs = int(totals[0] or 0), int(totals[1] or 0)

    if distinct_pins > MAX_PINS:
        return await _cluster_pins(session, bbox, conditions, total_jobs)

    statement = (
        _joined(
            sa.select(
                Company.slug,
                Company.name,
                Company.logo_url,
                CompanyLocation.id.label("location_id"),
                CompanyLocation.label,
                LAT,
                LNG,
                sa.func.count(Job.id).label("open_jobs"),
                CompanyLocation.geocode_confidence,
            )
        )
        .where(*conditions)
        .group_by(
            Company.slug,
            Company.name,
            Company.logo_url,
            CompanyLocation.id,
            CompanyLocation.label,
            CompanyLocation.geom,
            CompanyLocation.geocode_confidence,
        )
        .order_by(sa.desc(sa.func.count(Job.id)))
        .limit(MAX_PINS)
    )
    rows = (await session.execute(statement)).all()
    location_ids = [int(row.location_id) for row in rows]
    top_domains = await _top_domains(session, conditions, location_ids)

    pins: list[CompanyPin | AreaPin | ClusterPin] = [
        CompanyPin(
            company_slug=row.slug,
            name=row.name,
            logo_url=row.logo_url,
            location_id=int(row.location_id),
            label=row.label,
            lat=float(row[5]),
            lng=float(row[6]),
            open_jobs=int(row.open_jobs),
            top_domains=top_domains.get(int(row.location_id), []),
            geocode_confidence=GeocodeConfidence(row.geocode_confidence),
        )
        for row in rows
        if row[5] is not None and row[6] is not None
    ]

    return MapPinsResponse(
        level="company",
        clustered=False,
        total_companies=len(pins),
        total_jobs=total_jobs,
        pins=pins,
    )


async def _top_domains(
    session: AsyncSession,
    conditions: list[ColumnElement[bool]],
    location_ids: list[int],
) -> dict[int, list[Domain]]:
    """The three domains with the most open roles, per pin.

    A separate grouped query rather than an array_agg on the main one:
    aggregating distinct domains there returns an arbitrary three, and the pin
    label is supposed to say what the company is mostly hiring for.
    """
    if not location_ids:
        return {}

    statement = (
        _joined(sa.select(Job.location_id, Job.domain, sa.func.count(Job.id).label("n")))
        .where(*conditions, Job.location_id.in_(location_ids))
        .group_by(Job.location_id, Job.domain)
        .order_by(Job.location_id, sa.desc(sa.func.count(Job.id)))
    )
    grouped: defaultdict[int, list[Domain]] = defaultdict(list)
    for location_id, domain, _count in (await session.execute(statement)).all():
        bucket = grouped[int(location_id)]
        if len(bucket) < TOP_DOMAINS:
            bucket.append(Domain(domain))
    return dict(grouped)


async def _cluster_pins(
    session: AsyncSession,
    bbox: tuple[float, float, float, float],
    conditions: list[ColumnElement[bool]],
    total_jobs: int,
) -> MapPinsResponse:
    """Grid-snap the pins into cells. Cheap, deterministic, index-friendly."""
    cell = grid_size(bbox)
    snapped = sa.func.ST_SnapToGrid(POINT, cell)

    statement = (
        _joined(
            sa.select(
                sa.func.avg(LAT),
                sa.func.avg(LNG),
                sa.func.count(sa.distinct(Company.id)),
                sa.func.count(Job.id),
            )
        )
        .where(*conditions)
        .group_by(snapped)
        .order_by(sa.desc(sa.func.count(Job.id)))
        .limit(MAX_PINS)
    )
    rows = (await session.execute(statement)).all()

    clusters = [
        ClusterPin(lat=float(lat), lng=float(lng), companies=int(companies), jobs=int(jobs))
        for lat, lng, companies, jobs in rows
        if lat is not None and lng is not None
    ]
    return MapPinsResponse(
        level="cluster",
        clustered=True,
        total_companies=sum(cluster.companies for cluster in clusters),
        total_jobs=total_jobs,
        pins=list(clusters),
    )
