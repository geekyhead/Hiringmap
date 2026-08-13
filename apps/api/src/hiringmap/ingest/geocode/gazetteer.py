"""The shipped India gazetteer: our first and best geocoding hop.

Loaded once from ``data/gazetteer.yaml``. Everything here is a pure in-memory
lookup, so resolving a location costs nothing and needs no network.
"""

from __future__ import annotations

import functools
import pathlib
from dataclasses import dataclass
from typing import Any

import yaml

from hiringmap.enums import GeocodeConfidence
from hiringmap.fingerprint import normalize

GAZETTEER_PATH = pathlib.Path(__file__).resolve().parents[1] / "data" / "gazetteer.yaml"


@dataclass(frozen=True, slots=True)
class City:
    name: str
    state: str
    lat: float
    lng: float
    #: Where city-level pins are snapped to, so they land in the office
    #: district rather than the historic centre.
    hub_lat: float
    hub_lng: float


@dataclass(frozen=True, slots=True)
class Locality:
    name: str
    city: str
    lat: float
    lng: float


@dataclass(frozen=True, slots=True)
class GazetteerHit:
    lat: float
    lng: float
    confidence: GeocodeConfidence
    city: str
    state: str | None
    locality: str | None


class Gazetteer:
    def __init__(self, cities: list[City], localities: list[Locality]) -> None:
        self._cities = {city.name: city for city in cities}
        self._localities = {(loc.city, loc.name): loc for loc in localities}
        self._city_by_alias: dict[str, City] = {}
        self._locality_by_alias: dict[str, list[Locality]] = {}

        for city in cities:
            self._city_by_alias[normalize(city.name)] = city
        for locality in localities:
            self._locality_by_alias.setdefault(normalize(locality.name), []).append(locality)

    def register_city_alias(self, alias: str, city: City) -> None:
        self._city_by_alias.setdefault(normalize(alias), city)

    def register_locality_alias(self, alias: str, locality: Locality) -> None:
        # An alias equal to the canonical name would otherwise register the
        # same locality twice, making it look ambiguous and disabling it.
        bucket = self._locality_by_alias.setdefault(normalize(alias), [])
        if locality not in bucket:
            bucket.append(locality)

    @property
    def cities(self) -> dict[str, City]:
        return dict(self._cities)

    @property
    def localities(self) -> dict[tuple[str, str], Locality]:
        return dict(self._localities)

    def find_city(self, name: str | None) -> City | None:
        if not name:
            return None
        return self._city_by_alias.get(normalize(name))

    def find_locality(self, name: str | None, *, city: City | None = None) -> Locality | None:
        if not name:
            return None
        candidates = self._locality_by_alias.get(normalize(name))
        if not candidates:
            return None
        if city is not None:
            for candidate in candidates:
                if candidate.city == city.name:
                    return candidate
            # A locality name that exists elsewhere is not this city's.
            return None
        # Ambiguous without a city ("Sector 62" exists in more than one place):
        # refuse rather than guess.
        return candidates[0] if len(candidates) == 1 else None

    def resolve(
        self,
        *,
        city: str | None,
        locality: str | None,
        raw: str | None = None,
    ) -> GazetteerHit | None:
        """Best hit for a parsed location, most specific first.

        ``raw`` is scanned for a known locality when the parsed fields miss it,
        which catches strings like "Bagmane Tech Park, Bengaluru, KA".
        """
        # Boards do not agree on ordering: Greenhouse writes "Bengaluru,
        # Whitefield" while others write "Whitefield, Bengaluru". So the parsed
        # hints are tried first, and then the whole string is scanned. Position
        # is never trusted.
        matched_city = self.find_city(city) or self.find_city(locality)
        if matched_city is None and raw:
            matched_city = self._scan_for_city(raw)

        matched_locality = self.find_locality(locality, city=matched_city) or self.find_locality(
            city, city=matched_city
        )
        if matched_locality is None and raw:
            matched_locality = self._scan_for_locality(raw, matched_city)

        if matched_locality is not None:
            owner = self._cities.get(matched_locality.city)
            return GazetteerHit(
                lat=matched_locality.lat,
                lng=matched_locality.lng,
                confidence=GeocodeConfidence.LOCALITY,
                city=matched_locality.city,
                state=owner.state if owner else None,
                locality=matched_locality.name,
            )

        if matched_city is not None:
            return GazetteerHit(
                lat=matched_city.hub_lat,
                lng=matched_city.hub_lng,
                confidence=GeocodeConfidence.CITY,
                city=matched_city.name,
                state=matched_city.state,
                locality=None,
            )
        return None

    def _scan_for_city(self, raw: str) -> City | None:
        """Longest known city alias appearing anywhere in the string."""
        haystack = normalize(raw)
        best: City | None = None
        best_length = 0
        for alias, candidate in self._city_by_alias.items():
            if len(alias) > best_length and _contains_word(haystack, alias):
                best, best_length = candidate, len(alias)
        return best

    def _scan_for_locality(self, raw: str, city: City | None) -> Locality | None:
        """Longest-alias-first substring scan over the raw string.

        Longest first so "electronic city" is not shadowed by a shorter alias
        that happens to be a prefix.
        """
        haystack = normalize(raw)
        best: Locality | None = None
        best_length = 0
        for alias, candidates in self._locality_by_alias.items():
            if len(alias) <= best_length or not _contains_word(haystack, alias):
                continue
            for candidate in candidates:
                if city is not None and candidate.city != city.name:
                    continue
                if city is None and len(candidates) > 1:
                    continue
                best = candidate
                best_length = len(alias)
        return best

    def search(self, needle: str) -> tuple[list[City], list[Locality]]:
        """Cities and localities matching a partial query, aliases included.

        Alias matching is the point: the search box has to find Bengaluru when
        someone types "bangalore", which is the spelling most people still use.
        """
        needle = normalize(needle)
        if not needle:
            return [], []

        cities: dict[str, City] = {}
        for alias, city in self._city_by_alias.items():
            if alias.startswith(needle) or needle in alias:
                cities.setdefault(city.name, city)

        localities: dict[tuple[str, str], Locality] = {}
        for alias, candidates in self._locality_by_alias.items():
            if not (alias.startswith(needle) or needle in alias):
                continue
            for candidate in candidates:
                localities.setdefault((candidate.city, candidate.name), candidate)

        return list(cities.values()), list(localities.values())

    def normalize_city(self, name: str | None) -> str | None:
        """Canonical spelling for a city, or the input tidied up if unknown."""
        found = self.find_city(name)
        if found is not None:
            return found.name
        if not name:
            return None
        return " ".join(name.split()).strip() or None


def _contains_word(haystack: str, needle: str) -> bool:
    """Substring match on whole-word boundaries.

    Plain ``in`` would match "pune" inside "puneet" and "goa" inside "goal".
    Both strings are already normalized to lowercase words separated by single
    spaces, so padding is enough and a regex is not needed.
    """
    return f" {needle} " in f" {haystack} "


def _as_float(value: Any, field: str, context: str) -> float:
    if not isinstance(value, int | float) or isinstance(value, bool):
        raise ValueError(f"{context}: {field} must be a number, got {value!r}")
    return float(value)


def load_gazetteer(path: pathlib.Path | None = None) -> Gazetteer:
    source = path or GAZETTEER_PATH
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{source}: expected a mapping at the top level")

    raw_cities = data.get("cities") or []
    raw_localities = data.get("localities") or []
    if not isinstance(raw_cities, list) or not isinstance(raw_localities, list):
        raise ValueError(f"{source}: 'cities' and 'localities' must be lists")

    cities: list[City] = []
    city_aliases: list[tuple[str, City]] = []
    for entry in raw_cities:
        if not isinstance(entry, dict):
            raise ValueError(f"{source}: every city must be a mapping")
        name = entry.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{source}: city is missing a name: {entry!r}")
        lat = _as_float(entry.get("lat"), "lat", f"city {name}")
        lng = _as_float(entry.get("lng"), "lng", f"city {name}")
        hub = entry.get("tech_hub")
        if isinstance(hub, dict):
            hub_lat = _as_float(hub.get("lat"), "tech_hub.lat", f"city {name}")
            hub_lng = _as_float(hub.get("lng"), "tech_hub.lng", f"city {name}")
        else:
            hub_lat, hub_lng = lat, lng
        state = entry.get("state")
        city = City(
            name=name.strip(),
            state=str(state).strip() if isinstance(state, str) else "",
            lat=lat,
            lng=lng,
            hub_lat=hub_lat,
            hub_lng=hub_lng,
        )
        cities.append(city)
        for alias in entry.get("aliases") or []:
            if isinstance(alias, str):
                city_aliases.append((alias, city))

    known_city_names = {city.name for city in cities}
    localities: list[Locality] = []
    locality_aliases: list[tuple[str, Locality]] = []
    for entry in raw_localities:
        if not isinstance(entry, dict):
            raise ValueError(f"{source}: every locality must be a mapping")
        name = entry.get("name")
        city_name = entry.get("city")
        if not isinstance(name, str) or not isinstance(city_name, str):
            raise ValueError(f"{source}: locality needs 'name' and 'city': {entry!r}")
        if city_name not in known_city_names:
            raise ValueError(
                f"{source}: locality {name!r} references unknown city {city_name!r}. "
                "Add the city to the 'cities' list first."
            )
        locality = Locality(
            name=name.strip(),
            city=city_name.strip(),
            lat=_as_float(entry.get("lat"), "lat", f"locality {name}"),
            lng=_as_float(entry.get("lng"), "lng", f"locality {name}"),
        )
        localities.append(locality)
        for alias in entry.get("aliases") or []:
            if isinstance(alias, str):
                locality_aliases.append((alias, locality))

    gazetteer = Gazetteer(cities, localities)
    for alias, city in city_aliases:
        gazetteer.register_city_alias(alias, city)
    for alias, locality in locality_aliases:
        gazetteer.register_locality_alias(alias, locality)
    return gazetteer


@functools.lru_cache(maxsize=1)
def get_gazetteer() -> Gazetteer:
    return load_gazetteer()
