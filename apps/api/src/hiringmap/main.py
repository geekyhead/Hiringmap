"""FastAPI application factory."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from starlette.responses import JSONResponse

from hiringmap import __version__
from hiringmap.api.v1 import router as v1_router
from hiringmap.config import get_settings
from hiringmap.db import create_engine, create_redis, create_session_factory
from hiringmap.logging import configure_logging, get_logger
from hiringmap.rate_limit import limiter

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


async def rate_limit_handler(request: Request, exc: Exception) -> JSONResponse:
    limit = getattr(exc, "detail", "rate limit exceeded")
    log.info("api.rate_limited", path=request.url.path, limit=str(limit))
    return JSONResponse(
        status_code=429,
        content={"detail": "Too many requests. Slow down and try again shortly."},
    )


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

    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, rate_limit_handler)
    app.add_middleware(SlowAPIMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
        # The frontend reads the rate-limit budget to back off before it gets
        # a 429 while the user is panning.
        expose_headers=["X-RateLimit-Limit", "X-RateLimit-Remaining", "Retry-After"],
    )
    app.include_router(v1_router)
    return app


app = create_app()
