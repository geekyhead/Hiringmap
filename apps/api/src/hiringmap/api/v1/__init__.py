"""Version 1 of the public API."""

from __future__ import annotations

from fastapi import APIRouter

from hiringmap.api.v1 import companies, health, jobs, map, meta

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)
router.include_router(map.router)
router.include_router(companies.router)
router.include_router(jobs.router)
router.include_router(meta.router)

__all__ = ["router"]
