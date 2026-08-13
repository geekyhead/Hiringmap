"""Liveness and readiness.

``/health`` answers "is the process up". ``/health/ready`` answers "can it
serve traffic", which means Postgres, PostGIS and Redis all responding. Railway
should point its healthcheck at the readiness route.
"""

from __future__ import annotations

from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Response, status
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.config import Settings, get_settings
from hiringmap.db import get_redis, get_session
from hiringmap.logging import get_logger

log = get_logger(__name__)
router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]
    environment: str
    version: str


class ReadinessResponse(BaseModel):
    status: Literal["ready", "degraded"]
    database: bool
    postgis: str | None
    redis: bool


@router.get("/health", response_model=HealthResponse)
async def health(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    from hiringmap import __version__

    return HealthResponse(status="ok", environment=settings.environment, version=__version__)


@router.get("/health/ready", response_model=ReadinessResponse)
async def readiness(
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> ReadinessResponse:
    database_ok = False
    postgis_version: str | None = None
    try:
        postgis_version = (await session.execute(sa.text("SELECT postgis_version()"))).scalar_one()
        database_ok = True
    except Exception as exc:
        log.warning("readiness.database_failed", error=str(exc))

    redis_ok = False
    try:
        redis_ok = bool(await redis.ping())
    except Exception as exc:
        log.warning("readiness.redis_failed", error=str(exc))

    ready = database_ok and redis_ok
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        status="ready" if ready else "degraded",
        database=database_ok,
        postgis=postgis_version,
        redis=redis_ok,
    )
