"""Deterministic scatter for imprecise pins.

Twenty companies that only resolved to "Bengaluru" would otherwise stack on a
single pixel and read as one pin. Nudging each by a stable, hash-derived offset
makes them individually clickable without inventing precision -- the UI badges
these as approximate.

Stable across runs and across machines: the same input always lands in the same
spot, so pins do not jitter around between crawls.
"""

from __future__ import annotations

import hashlib
import math

#: Spread for city-confidence pins.
#:
#: The brief said ~300m. That turned out to be unusable: at zoom 12 one pixel
#: is about 37m, so 300m is an eight-pixel disc and the 29 companies that only
#: resolved to "Bengaluru" rendered as a single unclickable blob.
#:
#: 2.5km is about the span of an actual tech corridor, and these pins are
#: already badged "approximate" in the UI, so the wider scatter claims no
#: precision the data does not have -- it just makes each one reachable.
#: Shrink this once the JSON-LD or a street-level geocoder raises confidence.
DEFAULT_JITTER_METERS = 2500.0

_EARTH_RADIUS_METERS = 6_371_000.0


def _unit_interval(digest: bytes, offset: int) -> float:
    """Four digest bytes as a float in [0, 1)."""
    chunk = digest[offset : offset + 4]
    return int.from_bytes(chunk, "big") / 2**32


def jitter_point(
    lat: float,
    lng: float,
    key: str,
    *,
    radius_meters: float = DEFAULT_JITTER_METERS,
) -> tuple[float, float]:
    """Offset a point by up to ``radius_meters``, determined entirely by ``key``.

    Uses sqrt of the radial sample so points spread evenly over the disc rather
    than bunching at the centre.
    """
    if radius_meters <= 0:
        return lat, lng

    digest = hashlib.sha256(key.encode("utf-8")).digest()
    angle = _unit_interval(digest, 0) * 2 * math.pi
    distance = radius_meters * math.sqrt(_unit_interval(digest, 4))

    north_meters = distance * math.cos(angle)
    east_meters = distance * math.sin(angle)

    delta_lat = math.degrees(north_meters / _EARTH_RADIUS_METERS)
    # Longitude degrees shrink towards the poles; at India's latitudes the
    # correction is ~5-10%, small but free to get right.
    cos_lat = math.cos(math.radians(lat))
    if abs(cos_lat) < 1e-9:
        delta_lng = 0.0
    else:
        delta_lng = math.degrees(east_meters / (_EARTH_RADIUS_METERS * cos_lat))

    return lat + delta_lat, lng + delta_lng
