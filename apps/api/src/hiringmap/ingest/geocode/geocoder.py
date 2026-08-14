"""Cache-first geocoding.

Order, always:

1. ``geocode_cache``, keyed on a hash of the raw location string. A cached
   miss counts as a hit -- we asked once, nobody knew, do not ask again.
2. The shipped gazetteer. Pure, local, covers every metro we care about.
3. A Nominatim instance, if one is configured. See the note below.
4. A paid provider, if a key is configured.

City-confidence results are snapped to the city's tech hub and jittered, so
pins land in the office district and do not stack on one pixel.

**On public Nominatim.** The brief called for `nominatim.openstreetmap.org` at
1 req/sec. That is not usable: their robots.txt disallows `/search`, and the
OSMF usage policy separately forbids bulk geocoding, which is exactly what
filling this cache is. So the Nominatim provider stays off unless
``NOMINATIM_BASE_URL`` points somewhere other than the public host -- a
self-hosted instance, where both objections disappear.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Protocol

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.config import Settings, get_settings
from hiringmap.enums import GeocodeConfidence
from hiringmap.fingerprint import normalize
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.geocode.gazetteer import Gazetteer, get_gazetteer
from hiringmap.ingest.geocode.jitter import jitter_point
from hiringmap.ingest.types import RawLocation
from hiringmap.logging import get_logger
from hiringmap.models import GeocodeCache

log = get_logger(__name__)

PUBLIC_NOMINATIM_HOSTS = frozenset({"nominatim.openstreetmap.org"})


@dataclass(frozen=True, slots=True)
class GeocodeResult:
    lat: float
    lng: float
    confidence: GeocodeConfidence
    provider: str
    city: str | None
    state: str | None
    locality: str | None
    #: What the drawer shows, e.g. "Bengaluru, Whitefield".
    label: str


def cache_key(raw: str) -> str:
    return hashlib.sha256(normalize(raw).encode("utf-8")).hexdigest()


class GeocodeProvider(Protocol):
    name: str

    async def lookup(self, location: RawLocation) -> GeocodeResult | None: ...


class GazetteerProvider:
    """Local lookup. Always enabled, always first after the cache."""

    name = "gazetteer"

    def __init__(self, gazetteer: Gazetteer | None = None) -> None:
        self._gazetteer = gazetteer or get_gazetteer()

    async def lookup(self, location: RawLocation) -> GeocodeResult | None:
        hit = self._gazetteer.resolve(
            city=location.city, locality=location.locality, raw=location.raw
        )
        if hit is None:
            return None
        return GeocodeResult(
            lat=hit.lat,
            lng=hit.lng,
            confidence=hit.confidence,
            provider=self.name,
            city=hit.city,
            state=hit.state,
            locality=hit.locality,
            label=_label(hit.city, hit.locality),
        )


class NominatimProvider:
    """Structured search against a Nominatim instance.

    Refuses to run against the public OSM instance; see the module docstring.
    """

    name = "nominatim"

    def __init__(self, client: CrawlClient, settings: Settings | None = None) -> None:
        self._client = client
        self._settings = settings or get_settings()
        self._base = self._settings.nominatim_base_url.rstrip("/")

    @property
    def is_usable(self) -> bool:
        if not self._base:
            return False
        host = self._base.split("://", 1)[-1].split("/", 1)[0].lower()
        return host not in PUBLIC_NOMINATIM_HOSTS

    async def lookup(self, location: RawLocation) -> GeocodeResult | None:
        if not self.is_usable:
            return None
        try:
            payload = await self._client.get_json(
                f"{self._base}/search",
                params={
                    "q": location.raw,
                    "format": "jsonv2",
                    "countrycodes": "in",
                    "limit": 1,
                    "addressdetails": 1,
                },
            )
        except CrawlError as exc:
            log.info("geocode.nominatim_failed", query=location.raw, error=str(exc))
            return None

        if not isinstance(payload, list) or not payload:
            return None
        first = payload[0]
        if not isinstance(first, dict):
            return None
        try:
            lat = float(first["lat"])
            lng = float(first["lon"])
        except (KeyError, TypeError, ValueError):
            return None

        address = first.get("address") if isinstance(first.get("address"), dict) else {}
        city = _first_str(address, ("city", "town", "village", "state_district"))
        locality = _first_str(address, ("suburb", "neighbourhood", "city_district"))
        state = _first_str(address, ("state",))
        confidence = (
            GeocodeConfidence.EXACT
            if first.get("addresstype") in {"building", "house", "amenity", "office"}
            else GeocodeConfidence.LOCALITY
            if locality
            else GeocodeConfidence.CITY
        )
        return GeocodeResult(
            lat=lat,
            lng=lng,
            confidence=confidence,
            provider=self.name,
            city=city,
            state=state,
            locality=locality,
            label=_label(city, locality),
        )


class Geocoder:
    """Orchestrates cache and providers, and records misses."""

    def __init__(
        self,
        session: AsyncSession,
        *,
        providers: list[GeocodeProvider] | None = None,
        gazetteer: Gazetteer | None = None,
        settings: Settings | None = None,
    ) -> None:
        self._session = session
        self._settings = settings or get_settings()
        self._gazetteer = gazetteer or get_gazetteer()
        self._providers = (
            providers if providers is not None else [GazetteerProvider(self._gazetteer)]
        )
        self._memo: dict[str, GeocodeResult | None] = {}
        self.unresolved: dict[str, int] = {}
        self.stats = {"memo_hits": 0, "cache_hits": 0, "provider_hits": 0, "misses": 0}

    async def geocode(
        self, location: RawLocation, *, jitter_key: str | None = None
    ) -> GeocodeResult | None:
        if location.has_coordinates:
            # Adzuna and some JSON-LD pages hand us coordinates outright.
            assert location.lat is not None and location.lng is not None
            city = self._gazetteer.normalize_city(location.city)
            # A source that only knows the city hands back the same centroid
            # for every employer in it. Calling that EXACT would skip the
            # scatter below and pile hundreds of companies onto one point.
            precise = location.coordinates_are_precise
            from_source = GeocodeResult(
                lat=location.lat,
                lng=location.lng,
                confidence=GeocodeConfidence.EXACT if precise else GeocodeConfidence.CITY,
                provider="source",
                city=city,
                state=location.state,
                locality=location.locality,
                label=_label(city, location.locality),
            )
            return self._apply_jitter(from_source, location, jitter_key)

        key = cache_key(location.raw)
        if key in self._memo:
            self.stats["memo_hits"] += 1
            return self._apply_jitter(self._memo[key], location, jitter_key)

        cached = await self._read_cache(key)
        if cached is not None:
            self.stats["cache_hits"] += 1
            self._memo[key] = cached.result
            return self._apply_jitter(cached.result, location, jitter_key)

        result: GeocodeResult | None = None
        for provider in self._providers:
            result = await provider.lookup(location)
            if result is not None:
                self.stats["provider_hits"] += 1
                break

        if result is None:
            self.stats["misses"] += 1
            self.unresolved[location.raw] = self.unresolved.get(location.raw, 0) + 1
            log.info("geocode.unresolved", query=location.raw)

        await self._write_cache(key, location, result)
        self._memo[key] = result
        return self._apply_jitter(result, location, jitter_key)

    def _apply_jitter(
        self,
        result: GeocodeResult | None,
        location: RawLocation,
        jitter_key: str | None = None,
    ) -> GeocodeResult | None:
        """City-level hits get a stable nudge so pins do not stack.

        Keyed on the company first, falling back to the raw string. The raw
        string alone is not enough: an aggregator describes every Bengaluru
        posting as "Bengaluru, Karnataka, India", so hundreds of employers hash
        to one offset and land back on top of each other. What we are actually
        scattering is companies. Same company, same spot on every run.
        """
        if result is None or result.confidence is not GeocodeConfidence.CITY:
            return result
        seed = f"{jitter_key}|{location.raw}" if jitter_key else location.raw
        lat, lng = jitter_point(result.lat, result.lng, seed)
        return GeocodeResult(
            lat=lat,
            lng=lng,
            confidence=result.confidence,
            provider=result.provider,
            city=result.city,
            state=result.state,
            locality=result.locality,
            label=result.label,
        )

    async def _read_cache(self, key: str) -> _CachedRow | None:
        row = (
            await self._session.execute(
                sa.select(
                    GeocodeCache.lat,
                    GeocodeCache.lng,
                    GeocodeCache.confidence,
                    GeocodeCache.provider,
                    GeocodeCache.city,
                    GeocodeCache.locality,
                    GeocodeCache.state,
                    GeocodeCache.label,
                ).where(GeocodeCache.query_hash == key)
            )
        ).one_or_none()
        if row is None:
            return None

        lat, lng, confidence, provider, city, locality, state, label = row
        if lat is None or lng is None or confidence is None:
            # A cached miss. Still a hit: do not ask again.
            return _CachedRow(None)

        # Everything comes from the cache. Re-deriving the city from the raw
        # string here would make the fingerprint depend on whether the cache
        # was warm, which duplicates jobs on the second crawl.
        return _CachedRow(
            GeocodeResult(
                lat=lat,
                lng=lng,
                confidence=GeocodeConfidence(confidence),
                provider=provider,
                city=city,
                state=state,
                locality=locality,
                label=label or _label(city, locality),
            )
        )

    async def _write_cache(
        self, key: str, location: RawLocation, result: GeocodeResult | None
    ) -> None:
        await self._session.execute(
            insert(GeocodeCache)
            .values(
                query_hash=key,
                query_text=location.raw[:500],
                lat=result.lat if result else None,
                lng=result.lng if result else None,
                confidence=result.confidence if result else None,
                provider=result.provider if result else "none",
                city=result.city if result else None,
                locality=result.locality if result else None,
                state=result.state if result else None,
                label=result.label if result else None,
            )
            .on_conflict_do_nothing(index_elements=["query_hash"])
        )


@dataclass(frozen=True, slots=True)
class _CachedRow:
    result: GeocodeResult | None


def _first_str(mapping: object, keys: tuple[str, ...]) -> str | None:
    if not isinstance(mapping, dict):
        return None
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _label(city: str | None, locality: str | None) -> str:
    if city and locality:
        return f"{city}, {locality}"
    return city or locality or "Unknown"


def build_providers(
    client: CrawlClient | None,
    settings: Settings | None = None,
    gazetteer: Gazetteer | None = None,
) -> list[GeocodeProvider]:
    """The provider chain, in order, skipping anything not configured."""
    settings = settings or get_settings()
    providers: list[GeocodeProvider] = [GazetteerProvider(gazetteer)]
    if client is not None:
        nominatim = NominatimProvider(client, settings)
        if nominatim.is_usable:
            providers.append(nominatim)
        else:
            log.info(
                "geocode.nominatim_skipped",
                reason="public OSM instance disallows /search in robots.txt and "
                "forbids bulk geocoding; configure a self-hosted NOMINATIM_BASE_URL",
                configured=settings.nominatim_base_url,
            )
    return providers
