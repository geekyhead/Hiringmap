"""Redis response caching for the map.

Panning a map fires a request every few hundred milliseconds, and neighbouring
viewports overlap almost entirely. Rounding the bbox before hashing turns that
stream into a small number of distinct keys.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from redis.asyncio import Redis

from hiringmap.logging import get_logger

log = get_logger(__name__)

MAP_CACHE_TTL_SECONDS = 300
#: Rounding the viewport to this many decimals means small pans reuse an
#: entry. ~1km at India's latitudes, which is finer than a pin is accurate.
BBOX_PRECISION = 2


def bbox_cache_key(
    prefix: str,
    bbox: tuple[float, float, float, float],
    zoom: int,
    filter_hash: str,
) -> str:
    rounded = ",".join(f"{value:.{BBOX_PRECISION}f}" for value in bbox)
    raw = f"{prefix}|{rounded}|z{zoom}|{filter_hash}"
    return f"hm:{prefix}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:24]}"


async def cached_json(redis: Redis, key: str) -> Any | None:
    """Read a cached payload. A broken cache must never break a request."""
    try:
        raw = await redis.get(key)
    except Exception as exc:
        log.warning("cache.read_failed", key=key, error=str(exc))
        return None
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return None


async def store_json(
    redis: Redis, key: str, payload: Any, ttl: int = MAP_CACHE_TTL_SECONDS
) -> None:
    try:
        await redis.set(key, json.dumps(payload, default=str), ex=ttl)
    except Exception as exc:
        log.warning("cache.write_failed", key=key, error=str(exc))
