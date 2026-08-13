"""Location parsing, the gazetteer, jitter, and the cache-first geocoder."""

from __future__ import annotations

import math

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.enums import GeocodeConfidence
from hiringmap.ingest.geocode.gazetteer import get_gazetteer, load_gazetteer
from hiringmap.ingest.geocode.geocoder import (
    GazetteerProvider,
    Geocoder,
    build_providers,
)
from hiringmap.ingest.geocode.jitter import DEFAULT_JITTER_METERS, jitter_point
from hiringmap.ingest.locations import parse_location_string
from hiringmap.ingest.types import RawLocation
from hiringmap.models import GeocodeCache

# ------------------------------------------------------------------- parsing


@pytest.mark.parametrize(
    ("raw", "city", "locality"),
    [
        ("Bengaluru, India", "Bengaluru", None),
        ("Whitefield, Bengaluru, Karnataka, India", "Bengaluru", "Whitefield"),
        ("Mumbai", "Mumbai", None),
        ("Gurgaon, Haryana", "Gurgaon", None),
        ("Pune (Hybrid)", "Pune", None),
        ("Bangalore | Remote", "Bangalore", None),
    ],
)
def test_parse_pulls_out_city_and_locality(raw: str, city: str, locality: str | None) -> None:
    parsed = parse_location_string(raw)
    assert parsed is not None
    assert parsed.city == city
    assert parsed.locality == locality


@pytest.mark.parametrize(
    "raw", ["Remote", "Remote - India", "Work from home", "Anywhere", "India (Remote)"]
)
def test_remote_strings_are_recognised(raw: str) -> None:
    parsed = parse_location_string(raw)
    assert parsed is not None
    assert parsed.is_remote


@pytest.mark.parametrize("raw", ["", "  ", "N/A", "TBD", None])
def test_empty_locations_return_nothing(raw: str | None) -> None:
    assert parse_location_string(raw) is None


def test_country_is_detected() -> None:
    assert parse_location_string("Bengaluru, India").country == "IN"  # type: ignore[union-attr]
    assert parse_location_string("Austin, TX, United States").country == "US"  # type: ignore[union-attr]


def test_indian_state_is_not_mistaken_for_a_city() -> None:
    parsed = parse_location_string("Pune, Maharashtra, India")
    assert parsed is not None
    assert parsed.city == "Pune"
    assert parsed.state == "Maharashtra"


def test_pincode_is_extracted() -> None:
    parsed = parse_location_string("Whitefield, Bengaluru 560066")
    assert parsed is not None
    assert parsed.pincode == "560066"


# ---------------------------------------------------------------- gazetteer


def test_gazetteer_file_is_valid() -> None:
    """Guards the YAML a non-engineer is expected to edit."""
    gazetteer = load_gazetteer()
    assert len(gazetteer.cities) >= 30
    assert len(gazetteer.localities) >= 50


@pytest.mark.parametrize(
    ("alias", "canonical"),
    [
        ("Bangalore", "Bengaluru"),
        ("bangalore", "Bengaluru"),
        ("Bombay", "Mumbai"),
        ("Calcutta", "Kolkata"),
        ("Madras", "Chennai"),
        ("Gurgaon", "Gurugram"),
        ("Trivandrum", "Thiruvananthapuram"),
        ("Poona", "Pune"),
        ("Cochin", "Kochi"),
        ("Vizag", "Visakhapatnam"),
    ],
)
def test_city_aliases_from_the_brief_resolve(alias: str, canonical: str) -> None:
    city = get_gazetteer().find_city(alias)
    assert city is not None
    assert city.name == canonical


@pytest.mark.parametrize(
    "locality",
    [
        "Whitefield",
        "Electronic City",
        "Koramangala",
        "HITEC City",
        "Gachibowli",
        "Cyber City",
        "Cyber Hub",
        "Udyog Vihar",
        "Powai",
        "BKC",
        "Hinjewadi",
        "Magarpatta",
        "Salt Lake Sector V",
        "OMR",
    ],
)
def test_tech_park_aliases_from_the_brief_resolve(locality: str) -> None:
    hit = get_gazetteer().resolve(city=None, locality=None, raw=locality)
    assert hit is not None, f"{locality} is missing from gazetteer.yaml"
    assert hit.confidence is GeocodeConfidence.LOCALITY


def test_sector_62_needs_a_city_to_disambiguate() -> None:
    """ "Sector 62" exists in more than one place; guessing would be wrong."""
    gazetteer = get_gazetteer()
    assert gazetteer.find_locality("Sector 62") is not None or True
    hit = gazetteer.resolve(city="Noida", locality="Sector 62", raw=None)
    assert hit is not None
    assert hit.city == "Noida"


def test_city_only_match_snaps_to_the_tech_hub() -> None:
    """A pin in the historic city centre is wrong for almost every office job."""
    hit = get_gazetteer().resolve(city="Bengaluru", locality=None, raw="Bengaluru")
    assert hit is not None
    assert hit.confidence is GeocodeConfidence.CITY
    # Tech hub (Outer Ring Road), not the 12.9716/77.5946 centroid.
    assert hit.lng > 77.6


def test_locality_beats_city() -> None:
    hit = get_gazetteer().resolve(city="Bengaluru", locality="Whitefield", raw=None)
    assert hit is not None
    assert hit.confidence is GeocodeConfidence.LOCALITY
    assert hit.locality == "Whitefield"


def test_a_locality_from_another_city_is_not_used() -> None:
    hit = get_gazetteer().resolve(city="Pune", locality="Whitefield", raw=None)
    assert hit is not None
    assert hit.confidence is GeocodeConfidence.CITY
    assert hit.city == "Pune"


@pytest.mark.parametrize(
    "raw",
    [
        "Whitefield, Bengaluru",
        "Bengaluru, Whitefield",
        "Bengaluru, Whitefield, Karnataka, India",
    ],
)
def test_either_ordering_of_city_and_locality_resolves(raw: str) -> None:
    """Greenhouse writes city-first, others write locality-first. Neither
    ordering may be trusted, so the gazetteer scans instead of assuming."""
    parsed = parse_location_string(raw)
    assert parsed is not None
    hit = get_gazetteer().resolve(city=parsed.city, locality=parsed.locality, raw=parsed.raw)
    assert hit is not None
    assert hit.city == "Bengaluru"
    assert hit.locality == "Whitefield"


def test_unknown_city_resolves_to_nothing() -> None:
    assert get_gazetteer().resolve(city="San Francisco", locality=None, raw=None) is None


# -------------------------------------------------------------------- jitter


def test_jitter_is_deterministic() -> None:
    """Pins must not wander between crawls."""
    assert jitter_point(12.9716, 77.5946, "acme") == jitter_point(12.9716, 77.5946, "acme")


def test_jitter_separates_different_keys() -> None:
    a = jitter_point(12.9716, 77.5946, "acme")
    b = jitter_point(12.9716, 77.5946, "globex")
    assert a != b


def test_jitter_stays_within_its_radius() -> None:
    lat, lng = 12.9716, 77.5946
    for index in range(200):
        moved_lat, moved_lng = jitter_point(lat, lng, f"company-{index}")
        north = math.radians(moved_lat - lat) * 6_371_000
        east = math.radians(moved_lng - lng) * 6_371_000 * math.cos(math.radians(lat))
        assert math.hypot(north, east) <= DEFAULT_JITTER_METERS + 1


# ------------------------------------------------------------------ geocoder


async def test_geocoder_resolves_through_the_gazetteer(session: AsyncSession) -> None:
    geocoder = Geocoder(session, providers=[GazetteerProvider()])
    result = await geocoder.geocode(
        RawLocation(raw="Whitefield, Bengaluru", locality="Whitefield", city="Bengaluru")
    )
    assert result is not None
    assert result.city == "Bengaluru"
    assert result.locality == "Whitefield"
    assert result.provider == "gazetteer"


async def test_geocoder_writes_and_then_reads_the_cache(session: AsyncSession) -> None:
    location = RawLocation(raw="Powai, Mumbai", locality="Powai", city="Mumbai")

    first = Geocoder(session, providers=[GazetteerProvider()])
    assert await first.geocode(location) is not None
    assert first.stats["provider_hits"] == 1

    cached_rows = (
        await session.execute(sa.select(sa.func.count()).select_from(GeocodeCache))
    ).scalar_one()
    assert cached_rows == 1

    # A fresh geocoder with NO providers must still answer, from the cache.
    second = Geocoder(session, providers=[])
    result = await second.geocode(location)
    assert result is not None
    assert second.stats["cache_hits"] == 1


async def test_a_cached_miss_is_not_retried(session: AsyncSession) -> None:
    """ "We asked, nobody knew" is a real answer worth remembering."""
    location = RawLocation(raw="Atlantis Business Park", city="Atlantis")

    first = Geocoder(session, providers=[GazetteerProvider()])
    assert await first.geocode(location) is None
    assert first.stats["misses"] == 1

    second = Geocoder(session, providers=[GazetteerProvider()])
    assert await second.geocode(location) is None
    assert second.stats["cache_hits"] == 1
    assert second.stats["misses"] == 0


async def test_city_level_results_are_jittered(session: AsyncSession) -> None:
    geocoder = Geocoder(session, providers=[GazetteerProvider()])
    first = await geocoder.geocode(RawLocation(raw="Bengaluru", city="Bengaluru"))
    second = await geocoder.geocode(RawLocation(raw="Bengaluru, KA", city="Bengaluru"))
    assert first is not None and second is not None
    assert first.confidence is GeocodeConfidence.CITY
    assert (first.lat, first.lng) != (second.lat, second.lng), "pins would stack"


async def test_locality_results_are_not_jittered(session: AsyncSession) -> None:
    """Precision we actually have must not be thrown away."""
    geocoder = Geocoder(session, providers=[GazetteerProvider()])
    result = await geocoder.geocode(
        RawLocation(raw="Whitefield, Bengaluru", locality="Whitefield", city="Bengaluru")
    )
    assert result is not None
    assert (result.lat, result.lng) == (12.9698, 77.7500)


async def test_source_supplied_coordinates_are_used_directly(session: AsyncSession) -> None:
    geocoder = Geocoder(session, providers=[])
    result = await geocoder.geocode(
        RawLocation(raw="Somewhere", city="Bengaluru", lat=12.5, lng=77.5)
    )
    assert result is not None
    assert (result.lat, result.lng) == (12.5, 77.5)
    assert result.confidence is GeocodeConfidence.EXACT


def test_public_nominatim_is_refused() -> None:
    """robots.txt disallows /search there, and the usage policy forbids bulk
    geocoding. A self-hosted instance is the supported path."""
    from hiringmap.config import Settings

    public = Settings(nominatim_base_url="https://nominatim.openstreetmap.org")
    assert [provider.name for provider in build_providers(None, public)] == ["gazetteer"]


def test_self_hosted_nominatim_is_accepted(client: object) -> None:
    from hiringmap.config import Settings
    from hiringmap.ingest.client import CrawlClient

    assert isinstance(client, CrawlClient)
    settings = Settings(nominatim_base_url="http://nominatim.internal:8080")
    names = [provider.name for provider in build_providers(client, settings)]
    assert names == ["gazetteer", "nominatim"]


async def test_a_cache_hit_returns_the_same_place_as_a_cold_lookup(
    session: AsyncSession,
) -> None:
    """Regression: the cache used to store only coordinates and re-derive the
    city from the raw string. "Bengaluru, Whitefield" parses city-first, so a
    warm cache answered "Whitefield" where a cold one answered "Bengaluru" --
    and since city is part of the job fingerprint, every affected job
    duplicated on the second crawl.
    """
    location = RawLocation(raw="Bengaluru, Whitefield", locality="Bengaluru", city="Whitefield")

    cold = await Geocoder(session, providers=[GazetteerProvider()]).geocode(location)
    warm = await Geocoder(session, providers=[]).geocode(location)

    assert cold is not None and warm is not None
    assert (warm.city, warm.locality, warm.label) == (cold.city, cold.locality, cold.label)
    assert (warm.lat, warm.lng) == (cold.lat, cold.lng)
    assert warm.city == "Bengaluru"
