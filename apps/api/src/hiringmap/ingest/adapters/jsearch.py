"""JSearch (OpenWeb Ninja) via api.market. Tier 3 aggregator.

Reaches jobs no ATS board exposes -- companies on ATSs we cannot read, and
employers with no machine-readable board at all. Two things make it unusually
good for a map: it returns **exact coordinates** for most postings, which no
Tier 1 source does, and it flags whether an apply link goes straight to the
employer.

Two things make it worth handling carefully.

**Provenance is indirect.** JSearch aggregates Google for Jobs, which indexes
LinkedIn, Indeed, Naukri and the rest -- the sources this project deliberately
does not take. We are a paying API client rather than a crawler, so no crawling
rule is broken, but republishing those listings second-hand would defeat the
point of the rule. ``jsearch_excluded_publishers`` filters them out upstream,
so the promise stays true regardless of which aggregator gets added later.

**It is metered, and pagination billing is not linear.** One page costs 1x,
2-10 pages cost 2x, 11-20 cost 3x. So a single 20-page request returns 200
results for 3 credits (67 per credit) where twenty single-page requests would
cost 20 (10 per credit). Always ask for the whole run at once.

Transport is MCP over SSE rather than REST: JSON-RPC in, ``text/event-stream``
out, with the real payload JSON-encoded inside a text content block.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from collections.abc import AsyncIterator
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlsplit

from hiringmap.config import Settings, get_settings
from hiringmap.enums import EmploymentType, JobSource, SalaryPeriod, WorkMode
from hiringmap.ingest.client import CrawlClient, CrawlError, QuotaExhaustedError
from hiringmap.ingest.locations import parse_location_string
from hiringmap.ingest.types import RawCompany, RawJob, RawLocation, RawSalary
from hiringmap.logging import get_logger

log = get_logger(__name__)

#: 20 pages of 10 for 3 credits is the cheapest ratio the pricing allows.
PAGES_PER_REQUEST = 20
RESULTS_PER_PAGE = 10
#: Assembling 200 results server-side takes 30-90 seconds, well past the
#: default crawl timeout. Slow is not the same as broken.
REQUEST_TIMEOUT_SECONDS = 120.0

#: The plan's call allowance is gone. Arrives as a 429 inside a successful
#: JSON-RPC result, so it has to be recognised from the text.
_QUOTA_EXHAUSTED = re.compile(r"No more API calls left|429", re.IGNORECASE)

_EMPLOYMENT_TYPES: dict[str, EmploymentType] = {
    "FULLTIME": EmploymentType.FULL_TIME,
    "PARTTIME": EmploymentType.PART_TIME,
    "CONTRACTOR": EmploymentType.CONTRACT,
    "INTERN": EmploymentType.INTERNSHIP,
    "TEMPORARY": EmploymentType.TEMPORARY,
}

_SALARY_PERIODS: dict[str, SalaryPeriod] = {
    "HOUR": SalaryPeriod.HOUR,
    "DAY": SalaryPeriod.DAY,
    "WEEK": SalaryPeriod.WEEK,
    "MONTH": SalaryPeriod.MONTH,
    "YEAR": SalaryPeriod.YEAR,
}


class JSearchAdapter:
    """One instance per search query. ``target`` is the query string."""

    name = "jsearch"
    source = JobSource.JSEARCH
    priority = 50

    def __init__(
        self,
        client: CrawlClient,
        target: str,
        *,
        settings: Settings | None = None,
        country: str = "in",
    ) -> None:
        self.target = target
        self._client = client
        self._settings = settings or get_settings()
        self._country = country
        self._banned_hosts = self._settings.banned_apply_host_set

    async def discover(self) -> AsyncIterator[RawJob]:
        if not self._settings.jsearch_api_key:
            raise CrawlError("JSEARCH_API_KEY is not set")

        payload = await self._call(
            {
                "query": self.target,
                "country": self._country,
                "page": 1,
                "num_pages": PAGES_PER_REQUEST,
                "exclude_job_publishers": self._settings.jsearch_excluded_publishers,
            }
        )

        jobs = payload.get("data")
        if not isinstance(jobs, list):
            raise CrawlError(f"jsearch query {self.target!r} returned no data array")

        for entry in jobs:
            if not isinstance(entry, dict):
                continue
            job = self._to_raw_job(entry)
            if job is not None:
                yield job

    async def _call(self, arguments: dict[str, Any]) -> dict[str, Any]:
        response = await self._client.request(
            "POST",
            self._settings.jsearch_endpoint,
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self._settings.jsearch_api_key}",
            },
            json_body={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "get_search", "arguments": {"query": arguments}},
            },
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        return _unwrap_mcp(response.text, self.target)

    def _to_raw_job(self, entry: dict[str, Any]) -> RawJob | None:
        title = entry.get("job_title")
        employer = entry.get("employer_name")
        job_id = entry.get("job_id")
        if not isinstance(title, str) or not isinstance(employer, str) or not employer.strip():
            return None

        apply_url, is_direct = _best_apply_link(entry, self._banned_hosts)
        if apply_url is None:
            # Either there was no link at all, or every link pointed at a site
            # we have chosen not to send applicants to. Dropping the job is the
            # honest outcome: a pin whose Apply button goes nowhere is worse
            # than no pin.
            return None

        company = RawCompany(
            name=" ".join(employer.split()),
            website=_text(entry.get("employer_website")),
            # Logos are Google-hosted thumbnails. Stored as a reference only;
            # the logo pipeline fetches and re-hosts before anything renders it.
            logo_url=_text(entry.get("employer_logo")),
        )

        remote = entry.get("job_is_remote") is True
        return RawJob(
            source=self.source,
            company=company,
            title=" ".join(title.split()),
            apply_url=apply_url,
            source_url=_text(entry.get("job_google_link")) or apply_url,
            source_job_id=str(job_id)[:200] if job_id else None,
            locations=_locations(entry, remote=remote),
            description_text=_text(entry.get("job_description")),
            employment_type=_employment_type(entry),
            work_mode=WorkMode.REMOTE if remote else None,
            salary=_salary(entry),
            posted_at=_posted_at(entry.get("job_posted_at_datetime_utc")),
            # `is_direct` says the link goes to the employer rather than a
            # board. Recorded as the department hint so it survives into the
            # log line without inventing a column for it.
            department=None if is_direct else _text(entry.get("job_publisher")),
        )


def _unwrap_mcp(body: str, target: str) -> dict[str, Any]:
    """Pull the payload out of an SSE-framed JSON-RPC response.

    The useful JSON is doubly wrapped: an SSE ``data:`` line holds a JSON-RPC
    envelope, whose text content block holds the actual API response as a
    string.
    """
    lines = [line[6:] for line in body.splitlines() if line.startswith("data: ")]
    if not lines:
        raise CrawlError(f"jsearch query {target!r} returned no SSE data frame")

    try:
        envelope = json.loads(lines[-1])
    except json.JSONDecodeError as exc:
        raise CrawlError(f"jsearch query {target!r} returned invalid JSON-RPC: {exc}") from exc

    result = envelope.get("result")
    if not isinstance(result, dict):
        error = envelope.get("error")
        raise CrawlError(f"jsearch query {target!r} failed: {error}")

    content = result.get("content")
    text = content[0].get("text") if isinstance(content, list) and content else None
    if not isinstance(text, str):
        raise CrawlError(f"jsearch query {target!r} returned no content block")

    if result.get("isError"):
        # Upstream errors arrive as a plain string, not JSON.
        if _QUOTA_EXHAUSTED.search(text):
            raise QuotaExhaustedError(f"jsearch: {text[:160]}")
        raise CrawlError(f"jsearch query {target!r}: {text[:200]}")

    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CrawlError(f"jsearch query {target!r} returned invalid payload: {exc}") from exc
    if not isinstance(payload, dict):
        raise CrawlError(f"jsearch query {target!r} returned an unexpected payload")
    return payload


def _is_banned(url: str, banned: frozenset[str]) -> bool:
    """True when the link points at a site we do not send applicants to.

    Matched on the registrable tail so ``www.foundit.in`` and ``foundit.in``
    are the same host, without treating ``notfoundit.in`` as a match.
    """
    host = urlsplit(url).hostname
    if not host:
        return False
    host = host.lower()
    return any(host == bad or host.endswith("." + bad) for bad in banned)


def _best_apply_link(entry: dict[str, Any], banned: frozenset[str]) -> tuple[str | None, bool]:
    """Prefer an apply link that goes straight to the employer.

    ``apply_options`` lists every publisher carrying the job. A direct link is
    both better for the candidate and less likely to rot than a board redirect.

    Banned hosts are skipped at every step rather than only at the publisher
    level: excluding a publisher stops us taking *their* listing, but the same
    site can reappear as one of several apply options on someone else's, and
    picking it would break the promise just as thoroughly.
    """
    options = entry.get("apply_options")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and option.get("is_direct") is True:
                link = _text(option.get("apply_link"))
                if link and not _is_banned(link, banned):
                    return link, True
        for option in options:
            if isinstance(option, dict):
                link = _text(option.get("apply_link"))
                if link and not _is_banned(link, banned):
                    return link, False

    fallback = _text(entry.get("job_apply_link"))
    if fallback and _is_banned(fallback, banned):
        return None, False
    return fallback, entry.get("job_apply_is_direct") is True


def _locations(entry: dict[str, Any], *, remote: bool) -> list[RawLocation]:
    """Coordinates when the source has them, which is most of the time.

    They are city centroids rather than addresses -- 636 different Bengaluru
    employers came back on the identical point -- so they are marked imprecise
    and get scattered like any other city-level pin. Still worth taking: it
    places a posting in the right city without a geocoder round trip.
    """
    city = _text(entry.get("job_city"))
    state = _text(entry.get("job_state"))
    country = _text(entry.get("job_country"))
    display = _text(entry.get("job_location"))

    parts = [part for part in (city, state, country) if part]
    raw = display or ", ".join(parts)
    if not raw:
        return []

    latitude = _float(entry.get("job_latitude"))
    longitude = _float(entry.get("job_longitude"))

    if city is None and latitude is None:
        # Nothing to place and nothing to resolve; let the parser decide
        # whether this is a remote-only posting.
        parsed = parse_location_string(raw, force_remote=remote)
        return [parsed] if parsed else []

    return [
        RawLocation(
            raw=raw,
            city=city,
            state=state,
            country=country.upper() if country and len(country) == 2 else None,
            lat=latitude,
            lng=longitude,
            # These are city centroids, not addresses: every Bengaluru posting
            # comes back on the same point, whoever the employer is.
            coordinates_are_precise=False,
            is_remote=remote,
        )
    ]


def _employment_type(entry: dict[str, Any]) -> EmploymentType | None:
    types = entry.get("job_employment_types")
    if isinstance(types, list):
        for value in types:
            if isinstance(value, str) and value.upper() in _EMPLOYMENT_TYPES:
                return _EMPLOYMENT_TYPES[value.upper()]
    single = entry.get("job_employment_type")
    if isinstance(single, str):
        # The API writes "Full–time" with an en dash, so normalise separators.
        cleaned = single.upper().replace("-", "").replace("–", "").replace(" ", "")
        return _EMPLOYMENT_TYPES.get(cleaned)
    return None


def _salary(entry: dict[str, Any]) -> RawSalary | None:
    minimum = _decimal(entry.get("job_min_salary"))
    maximum = _decimal(entry.get("job_max_salary"))
    if minimum is None and maximum is None:
        return None
    period = None
    raw_period = entry.get("job_salary_period")
    if isinstance(raw_period, str):
        period = _SALARY_PERIODS.get(raw_period.upper())
    currency = _text(entry.get("job_salary_currency"))
    return RawSalary(
        min_amount=minimum,
        max_amount=maximum,
        currency=currency.upper()[:3] if currency else None,
        period=period,
    )


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip() and value.strip().lower() != "none":
        return " ".join(value.split())
    return None


def _float(value: Any) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed > 0 else None


def _posted_at(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)
