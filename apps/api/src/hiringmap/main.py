"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from hiringmap import __version__
from hiringmap.api.v1 import router as v1_router
from hiringmap.config import get_settings
from hiringmap.db import create_engine, create_redis, create_session_factory
from hiringmap.logging import configure_logging, get_logger

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    engine = create_engine(settings)
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)
    app.state.redis = create_redis(settings)
    log.info("api.startup", environment=settings.environment, version=__version__)
    try:
        yield
    finally:
        await app.state.redis.aclose()
        await engine.dispose()
        log.info("api.shutdown")


def create_app() -> FastAPI:
    configure_logging()
    settings = get_settings()

    app = FastAPI(
        title="HiringMap API",
        version=__version__,
        description="Map-first job discovery for India",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )
    app.include_router(v1_router)
    return app


app = create_app()
