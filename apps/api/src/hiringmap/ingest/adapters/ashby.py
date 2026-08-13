"""Ashby public job board API.

    https://api.ashbyhq.com/posting-api/job-board/{name}

Ashby is the richest Tier 1 source: it returns structured addresses, an
explicit ``isRemote`` flag, secondary locations, and optional compensation.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from decimal import Decimal, InvalidOperation
from typing import Any

from hiringmap.enums import EmploymentType, JobSource, SalaryPeriod, WorkMode
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.locations import parse_location_string
from hiringmap.ingest.types import RawCompany, RawJob, RawLocation, RawSalary
from hiringmap.logging import get_logger

log = get_logger(__name__)

API_ROOT = "https://api.ashbyhq.com/posting-api/job-board"

_EMPLOYMENT_TYPES: dict[str, EmploymentType] = {
    "fulltime": EmploymentType.FULL_TIME,
    "full_time": EmploymentType.FULL_TIME,
    "parttime": EmploymentType.PART_TIME,
    "part_time": EmploymentType.PART_TIME,
    "intern": EmploymentType.INTERNSHIP,
    "internship": EmploymentType.INTERNSHIP,
    "contract": EmploymentType.CONTRACT,
    "temporary": EmploymentType.TEMPORARY,
}

_SALARY_PERIODS: dict[str, SalaryPeriod] = {
    "hourly": SalaryPeriod.HOUR,
    "daily": SalaryPeriod.DAY,
    "weekly": SalaryPeriod.WEEK,
    "monthly": SalaryPeriod.MONTH,
    "annual": SalaryPeriod.YEAR,
    "yearly": SalaryPeriod.YEAR,
}


class AshbyAdapter:
    name = "ashby"
    source = JobSource.ASHBY
    priority = 30

    def __init__(self, client: CrawlClient, target: str) -> None:
        self.target = target
        self._client = client

    @property
    def board_url(self) -> str:
        return f"{API_ROOT}/{self.target}"

    async def discover(self) -> AsyncIterator[RawJob]:
        payload = await self._client.get_json(
            self.board_url, params={"includeCompensation": "true"}
        )
        if not isinstance(payload, dict):
            raise CrawlError(f"ashby board {self.target!r} returned an unexpected shape")

        jobs = payload.get("jobs")
        if not isinstance(jobs, list):
            raise CrawlError(f"ashby board {self.target!r} returned no jobs array")

        name = payload.get("name")
        company = RawCompany(
            name=str(name)
            if isinstance(name, str) and name
            else self.target.replace("-", " ").title(),
            careers_url=f"https://jobs.ashbyhq.com/{self.target}",
        )

        for entry in jobs:
            if not isinstance(entry, dict):
                continue
            # Unlisted postings are drafts or internal; they are not open roles.
            if entry.get("isListed") is False:
                continue
            job = self._to_raw_job(entry, company)
            if job is not None:
                yield job

    def _to_raw_job(self, entry: dict[str, Any], company: RawCompany) -> RawJob | None:
        title = entry.get("title")
        apply_url = entry.get("applyUrl") or entry.get("jobUrl")
        if not isinstance(title, str) or not isinstance(apply_url, str):
            return None
        source_url = entry.get("jobUrl")

        is_remote = entry.get("isRemote") is True
        locations = self._locations(entry, is_remote=is_remote)

        employment_type: EmploymentType | None = None
        raw_type = entry.get("employmentType")
        if isinstance(raw_type, str):
            employment_type = _EMPLOYMENT_TYPES.get(raw_type.strip().lower().replace(" ", ""))

        department = entry.get("department") or entry.get("team")

        return RawJob(
            source=self.source,
            company=company,
            title=title.strip(),
            apply_url=apply_url,
            source_url=source_url if isinstance(source_url, str) else apply_url,
            source_job_id=str(entry["id"]) if isinstance(entry.get("id"), str) else None,
            locations=locations,
            description_text=_description(entry),
            employment_type=employment_type,
            work_mode=WorkMode.REMOTE if is_remote else None,
            salary=_compensation(entry),
            posted_at=_parse_published_at(entry.get("publishedAt")),
            department=department if isinstance(department, str) else None,
        )

    def _locations(self, entry: dict[str, Any], *, is_remote: bool) -> list[RawLocation]:
        texts: list[str] = []
        primary = entry.get("location")
        if isinstance(primary, str) and primary.strip():
            texts.append(primary)

        secondary = entry.get("secondaryLocations")
        if isinstance(secondary, list):
            for item in secondary:
                if isinstance(item, dict) and isinstance(item.get("location"), str):
                    texts.append(item["location"])
                elif isinstance(item, str):
                    texts.append(item)

        # The structured address, when present, beats the display string.
        address = _structured_address(entry)

        results: list[RawLocation] = []
        seen: set[str] = set()
        for text in texts:
            parsed = parse_location_string(text, force_remote=is_remote)
            if parsed is None or parsed.raw in seen:
                continue
            seen.add(parsed.raw)
            if address is not None and parsed.city is None:
                parsed = RawLocation(
                    raw=parsed.raw,
                    locality=parsed.locality or address.locality,
                    city=address.city,
                    state=address.state,
                    country=address.country,
                    pincode=address.pincode,
                    is_remote=parsed.is_remote,
                )
            results.append(parsed)
        return results


def _structured_address(entry: dict[str, Any]) -> RawLocation | None:
    address = entry.get("address")
    if not isinstance(address, dict):
        return None
    postal = address.get("postalAddress")
    if not isinstance(postal, dict):
        return None
    city = postal.get("addressLocality")
    region = postal.get("addressRegion")
    country = postal.get("addressCountry")
    if not isinstance(city, str) and not isinstance(region, str):
        return None
    return RawLocation(
        raw=", ".join(
            part for part in (city, region, country) if isinstance(part, str) and part.strip()
        ),
        city=city if isinstance(city, str) else None,
        state=region if isinstance(region, str) else None,
        country=country if isinstance(country, str) else None,
    )


def _description(entry: dict[str, Any]) -> str | None:
    for key in ("descriptionPlain", "descriptionHtml", "description"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _compensation(entry: dict[str, Any]) -> RawSalary | None:
    compensation = entry.get("compensation")
    if not isinstance(compensation, dict):
        return None
    tiers = compensation.get("compensationTiers")
    if not isinstance(tiers, list):
        return None

    for tier in tiers:
        if not isinstance(tier, dict):
            continue
        components = tier.get("components")
        if not isinstance(components, list):
            continue
        for component in components:
            if not isinstance(component, dict):
                continue
            if component.get("compensationType") != "Salary":
                continue
            minimum = _to_decimal(component.get("minValue"))
            maximum = _to_decimal(component.get("maxValue"))
            if minimum is None and maximum is None:
                continue
            currency = component.get("currencyCode")
            interval = component.get("interval")
            period: SalaryPeriod | None = None
            if isinstance(interval, str):
                period = _SALARY_PERIODS.get(interval.strip().lower().removeprefix("per "))
            return RawSalary(
                min_amount=minimum,
                max_amount=maximum,
                currency=currency.upper() if isinstance(currency, str) else None,
                period=period,
            )
    return None


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _parse_published_at(value: Any) -> dt.datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)
