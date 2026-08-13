"""Rate limiting for the public API.

Backed by Redis so the limit is shared across processes -- a per-process
limiter on three workers is really three times the limit.

Keyed on the authenticated user when there is one, and on the client IP
otherwise, so one signed-in user on a shared office NAT cannot exhaust the
budget for everyone behind it.
"""

from __future__ import annotations

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from hiringmap.config import get_settings


def rate_limit_key(request: Request) -> str:
    user_id = getattr(request.state, "user_id", None)
    if user_id:
        return f"user:{user_id}"
    # X-Forwarded-For is set by Railway's proxy; slowapi reads it when the
    # header is present and falls back to the socket address.
    return f"ip:{get_remote_address(request)}"


def _storage_uri() -> str:
    settings = get_settings()
    # In tests and local runs without Redis, slowapi falls back to memory
    # storage rather than failing every request.
    return settings.redis_url or "memory://"


limiter = Limiter(
    key_func=rate_limit_key,
    storage_uri=_storage_uri(),
    default_limits=[],
    headers_enabled=True,
    strategy="fixed-window",
)
