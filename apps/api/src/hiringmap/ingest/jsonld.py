"""schema.org JobPosting extraction.

Careers pages that want to appear in Google for Jobs embed a
``<script type="application/ld+json">`` block describing the role. That markup
is a published, machine-readable contract -- which makes it the single
highest-leverage generic source we have, and the only one that reaches
companies running their own careers site instead of a hosted ATS.

This module only reads markup. Fetching, robots compliance and rate limiting
belong to CrawlClient; placing and classifying belong to the pipeline.
"""

from __future__ import annotations

import datetime as dt
import json
from decimal import Decimal, InvalidOperation
from typing import Any

from selectolax.parser import HTMLParser

from hiringmap.enums import EmploymentType, SalaryPeriod
from hiringmap.ingest.locations import parse_location_string
from hiringmap.ingest.types import RawLocation, RawSalary
from hiringmap.logging import get_logger

log = get_logger(__name__)

#: schema.org employmentType values, plus the spellings sites actually use.
EMPLOYMENT_TYPES: dict[str, EmploymentType] = {
    "full_time": EmploymentType.FULL_TIME,
    "fulltime": EmploymentType.FULL_TIME,
    "full time": EmploymentType.FULL_TIME,
    "permanent": EmploymentType.FULL_TIME,
    "part_time": EmploymentType.PART_TIME,
    "parttime": EmploymentType.PART_TIME,
    "part time": EmploymentType.PART_TIME,
    "contractor": EmploymentType.CONTRACT,
    "contract": EmploymentType.CONTRACT,
    "temporary": EmploymentType.TEMPORARY,
    "per_diem": EmploymentType.TEMPORARY,
    "intern": EmploymentType.INTERNSHIP,
    "internship": EmploymentType.INTERNSHIP,
    "volunteer": EmploymentType.OTHER,
    "other": EmploymentType.OTHER,
}

#: schema.org unitText on the salary QuantitativeValue.
SALARY_PERIODS: dict[str, SalaryPeriod] = {
    "hour": SalaryPeriod.HOUR,
    "hourly": SalaryPeriod.HOUR,
    "day": SalaryPeriod.DAY,
    "daily": SalaryPeriod.DAY,
    "week": SalaryPeriod.WEEK,
    "weekly": SalaryPeriod.WEEK,
    "month": SalaryPeriod.MONTH,
    "monthly": SalaryPeriod.MONTH,
    "year": SalaryPeriod.YEAR,
    "yearly": SalaryPeriod.YEAR,
    "annual": SalaryPeriod.YEAR,
}

REMOTE_LOCATION_TYPE = "telecommute"


def iter_json_ld(html: str) -> list[Any]:
    """Every parsed ld+json block on the page. Broken blocks are skipped.

    Malformed JSON-LD is common enough that one bad block must not cost us the
    page -- sites frequently ship a valid JobPosting alongside a broken
    BreadcrumbList.
    """
    documents: list[Any] = []
    for node in HTMLParser(html).css('script[type="application/ld+json"]'):
        raw = node.text(strip=False)
        if not raw or not raw.strip():
            continue
        try:
            documents.append(json.loads(raw))
        except json.JSONDecodeError:
            # A few sites emit unescaped newlines inside strings. One retry
            # with control characters allowed rescues most of them.
            try:
                documents.append(json.loads(raw, strict=False))
            except json.JSONDecodeError:
                continue
    return documents


def _types_of(node: Any) -> set[str]:
    if not isinstance(node, dict):
        return set()
    raw = node.get("@type")
    if isinstance(raw, str):
        return {raw.lower()}
    if isinstance(raw, list):
        return {item.lower() for item in raw if isinstance(item, str)}
    return set()


def find_job_postings(documents: list[Any]) -> list[dict[str, Any]]:
    """Walk arbitrarily nested JSON-LD and return every JobPosting.

    Postings turn up at the top level, inside ``@graph``, and wrapped in an
    ``ItemList`` of ``ListItem``s on index pages. Rather than special-case each
    shape, walk everything.
    """
    postings: list[dict[str, Any]] = []
    seen: set[int] = set()

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 8:
            return
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if not isinstance(node, dict):
            return
        if "jobposting" in _types_of(node) and id(node) not in seen:
            seen.add(id(node))
            postings.append(node)
            # A JobPosting never nests another; stop descending.
            return
        for value in node.values():
            if isinstance(value, dict | list):
                walk(value, depth + 1)

    for document in documents:
        walk(document)
    return postings


def _first(value: Any) -> Any:
    """schema.org allows a bare value or a list almost everywhere."""
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _text(value: Any) -> str | None:
    value = _first(value)
    if isinstance(value, str) and value.strip():
        return " ".join(value.split())
    if isinstance(value, dict):
        for key in ("name", "value", "@value"):
            nested = value.get(key)
            if isinstance(nested, str) and nested.strip():
                return " ".join(nested.split())
    return None


def parse_datetime(value: Any) -> dt.datetime | None:
    raw = _text(value)
    if raw is None:
        return None
    candidate = raw.replace("Z", "+00:00")
    for text in (candidate, candidate[:10]):
        try:
            parsed = dt.datetime.fromisoformat(text)
        except ValueError:
            continue
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)
    return None


def parse_employment_type(value: Any) -> EmploymentType | None:
    raw = _first(value)
    if isinstance(raw, list):
        raw = raw[0] if raw else None
    if not isinstance(raw, str):
        return None
    return EMPLOYMENT_TYPES.get(raw.strip().lower().replace("-", "_"))


def _decimal(value: Any) -> Decimal | None:
    value = _first(value)
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return result if result > 0 else None


def parse_salary(node: Any) -> RawSalary | None:
    base = _first(node)
    if not isinstance(base, dict):
        return None
    amount = _first(base.get("value"))
    currency = _text(base.get("currency")) or _text(base.get("currencyCode"))

    minimum = maximum = None
    period: SalaryPeriod | None = None
    if isinstance(amount, dict):
        minimum = _decimal(amount.get("minValue"))
        maximum = _decimal(amount.get("maxValue"))
        if minimum is None and maximum is None:
            minimum = maximum = _decimal(amount.get("value"))
        unit = _text(amount.get("unitText")) or _text(amount.get("unitCode"))
        if unit:
            period = SALARY_PERIODS.get(unit.strip().lower())
    else:
        minimum = maximum = _decimal(amount)

    if minimum is None and maximum is None:
        return None
    return RawSalary(
        min_amount=minimum,
        max_amount=maximum,
        currency=currency.upper()[:3] if currency else None,
        period=period,
    )


def _address_to_location(address: Any, geo: Any, *, is_remote: bool) -> RawLocation | None:
    if not isinstance(address, dict):
        return None
    locality = _text(address.get("addressLocality"))
    region = _text(address.get("addressRegion"))
    country = _text(address.get("addressCountry"))
    street = _text(address.get("streetAddress"))
    postal = _text(address.get("postalCode"))

    parts = [part for part in (street, locality, region, country) if part]
    if not parts:
        return None

    latitude = longitude = None
    geo_node = _first(geo)
    if isinstance(geo_node, dict):
        try:
            latitude = float(geo_node["latitude"])
            longitude = float(geo_node["longitude"])
        except (KeyError, TypeError, ValueError):
            latitude = longitude = None

    # The street address is the reason this source beats an ATS board: it can
    # resolve to a locality rather than a city centroid.
    parsed_country = None
    if country:
        hint = parse_location_string(country)
        parsed_country = hint.country if hint else None
        if parsed_country is None and len(country) == 2:
            parsed_country = country.upper()

    return RawLocation(
        raw=", ".join(parts),
        locality=street or None,
        city=locality,
        state=region,
        country=parsed_country,
        pincode=postal if postal and postal.isdigit() else None,
        lat=latitude,
        lng=longitude,
        is_remote=is_remote,
    )


def parse_locations(posting: dict[str, Any]) -> tuple[list[RawLocation], bool]:
    """Locations plus whether the posting is remote.

    ``jobLocationType: TELECOMMUTE`` is the schema.org remote marker, and it
    can appear alongside a real office, which means hybrid.
    """
    location_type = _text(posting.get("jobLocationType")) or ""
    is_remote = REMOTE_LOCATION_TYPE in location_type.lower()

    raw_nodes = posting.get("jobLocation")
    nodes = raw_nodes if isinstance(raw_nodes, list) else [raw_nodes]

    locations: list[RawLocation] = []
    seen: set[str] = set()
    for node in nodes:
        if not isinstance(node, dict):
            continue
        parsed = _address_to_location(node.get("address"), node.get("geo"), is_remote=is_remote)
        if parsed is None:
            fallback = _text(node.get("name"))
            parsed = parse_location_string(fallback, force_remote=is_remote) if fallback else None
        if parsed is not None and parsed.raw not in seen:
            seen.add(parsed.raw)
            locations.append(parsed)

    if not locations and is_remote:
        # Remote-only postings say where they will hire via
        # applicantLocationRequirements.
        requirement = _text(
            _first(posting.get("applicantLocationRequirements")) or posting.get("jobLocationType")
        )
        parsed = parse_location_string(requirement, force_remote=True) if requirement else None
        if parsed is not None:
            locations.append(parsed)

    return locations, is_remote


def parse_identifier(posting: dict[str, Any]) -> str | None:
    identifier = _first(posting.get("identifier"))
    if isinstance(identifier, str):
        return identifier.strip()[:200] or None
    if isinstance(identifier, dict):
        value = identifier.get("value") or identifier.get("name")
        if isinstance(value, str | int):
            return str(value).strip()[:200] or None
    return None


def parse_organization(posting: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """(name, website, logo) from hiringOrganization."""
    organization = _first(posting.get("hiringOrganization"))
    if not isinstance(organization, dict):
        return _text(posting.get("hiringOrganization")), None, None
    name = _text(organization.get("name"))
    website = _text(organization.get("sameAs")) or _text(organization.get("url"))
    logo = organization.get("logo")
    logo_url = _text(logo) if not isinstance(logo, dict) else _text(logo.get("url"))
    return name, website, logo_url
