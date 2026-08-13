"""Supabase JWT verification.

The map is public: nothing here gates a read. Auth exists so that a signed-in
user's apply clicks can be attributed, and so Phase 4 has saved jobs and alerts
to hang off.

Every dependency degrades to anonymous rather than rejecting. A misconfigured
or expired token must not turn a public map into a 401.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, Request, status

from hiringmap.config import Settings, get_settings
from hiringmap.logging import get_logger

log = get_logger(__name__)

BEARER = "bearer"


def _decode(token: str, settings: Settings) -> dict[str, Any] | None:
    if not settings.supabase_jwt_secret:
        log.debug("auth.not_configured")
        return None
    try:
        payload: dict[str, Any] = jwt.decode(
            token,
            settings.supabase_jwt_secret,
            algorithms=["HS256"],
            audience="authenticated",
            options={"require": ["exp", "sub"]},
        )
    except jwt.PyJWTError as exc:
        log.info("auth.token_rejected", error=str(exc))
        return None
    return payload


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("Authorization")
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    if scheme.strip().lower() != BEARER or not token.strip():
        return None
    return token.strip()


async def current_user_id(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> uuid.UUID | None:
    """The signed-in user, or None. Never raises."""
    token = _bearer_token(request)
    if token is None:
        return None

    payload = _decode(token, settings)
    if payload is None:
        return None

    subject = payload.get("sub")
    try:
        user_id = uuid.UUID(str(subject))
    except (TypeError, ValueError):
        return None

    # Stashed for the rate limiter, which prefers a user key over an IP.
    request.state.user_id = str(user_id)
    return user_id


OptionalUser = Annotated[uuid.UUID | None, Depends(current_user_id)]


async def require_user(user_id: OptionalUser) -> uuid.UUID:
    """For the routes Phase 4 adds: saved jobs, alerts, preferences."""
    if user_id is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            detail="Sign in to use this",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user_id


RequiredUser = Annotated[uuid.UUID, Depends(require_user)]
