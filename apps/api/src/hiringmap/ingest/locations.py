"""Parsing the free-text location strings that job boards emit.

Deliberately knows nothing about aliases, gazetteers or coordinates -- it only
splits a string into plausible parts so adapters stay pure. Canonicalisation
happens later, in ``ingest.geocode``.
"""

from __future__ import annotations

import re

from hiringmap.ingest.types import RawLocation

_REMOTE = re.compile(
    r"\b(remote|work\s*from\s*home|wfh|anywhere|distributed|virtual|telecommute)\b",
    re.IGNORECASE,
)
#: "Remote - India", "Remote (US)", "India (Remote)" all mean a real country
#: with remote work, not a location we should throw away.
_HYBRID_HINT = re.compile(r"\bhybrid\b", re.IGNORECASE)
_SPLIT = re.compile(r"\s*(?:,|\||/|;|–|—| - )\s*")
_PARENTHETICAL = re.compile(r"\s*\(([^)]*)\)\s*")

#: Enough to recognise India in the strings boards actually produce. Country
#: handling stays data-driven rather than a hardcoded "IN" check so adding a
#: second country later is a config change.
_COUNTRY_ALIASES: dict[str, str] = {
    "india": "IN",
    "in": "IN",
    "ind": "IN",
    "bharat": "IN",
    "united states": "US",
    "usa": "US",
    "us": "US",
    "united states of america": "US",
    "united kingdom": "GB",
    "uk": "GB",
    "gb": "GB",
    "canada": "CA",
    "germany": "DE",
    "singapore": "SG",
    "australia": "AU",
    "ireland": "IE",
    "netherlands": "NL",
    "france": "FR",
    "poland": "PL",
    "spain": "ES",
    "portugal": "PT",
    "brazil": "BR",
    "mexico": "MX",
    "japan": "JP",
    "china": "CN",
    "uae": "AE",
    "united arab emirates": "AE",
    "philippines": "PH",
    "indonesia": "ID",
    "vietnam": "VN",
    "israel": "IL",
    "south africa": "ZA",
    "new zealand": "NZ",
    "switzerland": "CH",
    "sweden": "SE",
    "argentina": "AR",
    "colombia": "CO",
    "nigeria": "NG",
    "kenya": "KE",
    "egypt": "EG",
    "turkey": "TR",
    "italy": "IT",
    # Neighbours worth naming explicitly: several share city names with India
    # ("Hyderabad, Pakistan"), and without the country they would resolve to the
    # Indian gazetteer entry.
    "pakistan": "PK",
    "bangladesh": "BD",
    "sri lanka": "LK",
    "nepal": "NP",
    "bhutan": "BT",
    "myanmar": "MM",
    "maldives": "MV",
}

#: Indian states and union territories, so a "Karnataka" segment is understood
#: as a state rather than mistaken for a city.
_INDIAN_STATES: frozenset[str] = frozenset(
    {
        "andhra pradesh",
        "arunachal pradesh",
        "assam",
        "bihar",
        "chhattisgarh",
        "goa",
        "gujarat",
        "haryana",
        "himachal pradesh",
        "jharkhand",
        "karnataka",
        "kerala",
        "madhya pradesh",
        "maharashtra",
        "manipur",
        "meghalaya",
        "mizoram",
        "nagaland",
        "odisha",
        "orissa",
        "punjab",
        "rajasthan",
        "sikkim",
        "tamil nadu",
        "telangana",
        "tripura",
        "uttar pradesh",
        "uttarakhand",
        "west bengal",
        "andaman and nicobar islands",
        "chandigarh",
        "dadra and nagar haveli and daman and diu",
        "delhi",
        "nct of delhi",
        "jammu and kashmir",
        "ladakh",
        "lakshadweep",
        "puducherry",
        "pondicherry",
    }
)

_PINCODE = re.compile(r"\b(\d{6})\b")
#: Strings that carry no geography at all.
_EMPTY_VALUES = frozenset({"", "-", "n/a", "na", "none", "unspecified", "tbd", "multiple"})


def _country_code(value: str) -> str | None:
    return _COUNTRY_ALIASES.get(value.strip().lower())


def parse_location_string(text: str | None, *, force_remote: bool = False) -> RawLocation | None:
    """Split a board's location string into parts.

    Returns ``None`` only when the string carries no information at all. A
    remote-only string still returns a location so the pipeline can mark the
    job remote rather than silently dropping it.
    """
    if text is None:
        return None
    raw = " ".join(text.split()).strip(" ,;|-")
    if raw.lower() in _EMPTY_VALUES:
        return None

    is_remote = force_remote or bool(_REMOTE.search(raw))

    # Pull parenthetical hints out before splitting: "Bengaluru (Hybrid)".
    working = _PARENTHETICAL.sub(", ", raw).strip(" ,")
    segments = [segment.strip() for segment in _SPLIT.split(working) if segment.strip()]
    segments = [s for s in segments if s.lower() not in _EMPTY_VALUES]
    # Drop the words that describe the arrangement, not the place.
    meaningful = [s for s in segments if not _REMOTE.fullmatch(s) and not _HYBRID_HINT.fullmatch(s)]

    pincode_match = _PINCODE.search(raw)
    pincode = pincode_match.group(1) if pincode_match else None

    country: str | None = None
    state: str | None = None
    city: str | None = None
    locality: str | None = None

    remaining = list(meaningful)

    if remaining:
        code = _country_code(remaining[-1])
        if code is not None:
            country = code
            remaining.pop()

    if remaining and remaining[-1].strip().lower() in _INDIAN_STATES:
        state = remaining.pop().strip()
        country = country or "IN"

    if remaining:
        # Boards write most-specific-first: "Whitefield, Bengaluru".
        city = remaining[-1].strip()
        if len(remaining) > 1:
            locality = remaining[-2].strip()

    if city is None and not is_remote:
        return None

    return RawLocation(
        raw=raw,
        locality=locality,
        city=city,
        state=state,
        country=country,
        pincode=pincode,
        is_remote=is_remote,
    )


def is_country(location: RawLocation, code: str) -> bool | None:
    """True/False when the country is known, None when the string never said.

    Tri-state on purpose: a location with no country is usually India on an
    Indian company's board, and treating unknown as "not India" would drop most
    of the corpus.
    """
    if location.country is None:
        return None
    return location.country == code
