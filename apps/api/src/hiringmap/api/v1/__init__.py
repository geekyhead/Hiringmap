"""Version 1 of the public API."""

from __future__ import annotations

from fastapi import APIRouter

from hiringmap.api.v1 import health

router = APIRouter(prefix="/api/v1")
router.include_router(health.router)

__all__ = ["router"]
