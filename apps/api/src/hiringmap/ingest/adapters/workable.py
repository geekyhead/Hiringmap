"""Workable public job board widget API.

    https://apply.workable.com/api/v1/widget/accounts/{token}?details=true

The endpoint that powers Workable's own embeddable careers widget, so it is
meant to be read by third parties. One request returns the account name and
every published job with structured locations and descriptions.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from typing import Any

from hiringmap.enums import EmploymentType, JobSource, WorkMode
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.locations import parse_location_string
from hiringmap.ingest.types import RawCompany, RawJob, RawLocation
from hiringmap.logging import get_logger

log = get_logger(__name__)

API_ROOT = "https://apply.workable.com/api/v1/widget/accounts"

_EMPLOYMENT_TYPES: dict[str, EmploymentType] = {
    "full-time": EmploymentType.FULL_TIME,
    "fulltime": EmploymentType.FULL_TIME,
    "part-time": EmploymentType.PART_TIME,
    "parttime": EmploymentType.PART_TIME,
    "contract": EmploymentType.CONTRACT,
    "contractor": EmploymentType.CONTRACT,
    "temporary": EmploymentType.TEMPORARY,
    "internship": EmploymentType.INTERNSHIP,
    "intern": EmploymentType.INTERNSHIP,
}


class WorkableAdapter:
    name = "workable"
    source = JobSource.WORKABLE
    priority = 30

    def __init__(self, client: CrawlClient, target: str) -> None:
        self.target = target
        self._client = client

    @property
    def account_url(self) -> str:
        return f"{API_ROOT}/{self.target}"

    async def discover(self) -> AsyncIterator[RawJob]:
        payload = await self._client.get_json(self.account_url, params={"details": "true"})
        if not isinstance(payload, dict):
            raise CrawlError(f"workable account {self.target!r} returned an unexpected shape")

        jobs = payload.get("jobs")
        if not isinstance(jobs, list):
            raise CrawlError(f"workable account {self.target!r} returned no jobs array")

        name = payload.get("name")
        company = RawCompany(
            name=str(name)
            if isinstance(name, str) and name
            else self.target.replace("-", " ").title(),
            careers_url=f"https://apply.workable.com/{self.target}/",
        )

        for entry in jobs:
            if not isinstance(entry, dict):
                continue
            job = self._to_raw_job(entry, company)
            if job is not None:
                yield job

    def _to_raw_job(self, entry: dict[str, Any], company: RawCompany) -> RawJob | None:
        title = entry.get("title")
        if not isinstance(title, str) or not title.strip():
            return None

        apply_url = entry.get("application_url") or entry.get("url") or entry.get("shortlink")
        if not isinstance(apply_url, str):
            return None
        raw_source_url = entry.get("url")
        source_url = raw_source_url if isinstance(raw_source_url, str) else apply_url

        remote = entry.get("telecommuting") is True
        locations = self._locations(entry, remote=remote)

        employment_type: EmploymentType | None = None
        raw_type = entry.get("employment_type")
        if isinstance(raw_type, str):
            employment_type = _EMPLOYMENT_TYPES.get(raw_type.strip().lower())

        department = entry.get("department")
        return RawJob(
            source=self.source,
            company=company,
            title=" ".join(title.split()),
            apply_url=apply_url,
            source_url=source_url,
            source_job_id=str(entry["shortcode"]) if entry.get("shortcode") else None,
            locations=locations,
            description_text=entry.get("description")
            if isinstance(entry.get("description"), str)
            else None,
            employment_type=employment_type,
            work_mode=WorkMode.REMOTE if remote else None,
            posted_at=_parse_date(entry.get("published_on") or entry.get("created_at")),
            department=department if isinstance(department, str) and department else None,
        )

    def _locations(self, entry: dict[str, Any], *, remote: bool) -> list[RawLocation]:
        """Prefer the structured `locations` array; fall back to the flat fields.

        The array carries an ISO country code, which is what the India filter
        keys off, so it is worth preferring even when both are present.
        """
        results: list[RawLocation] = []
        seen: set[str] = set()

        structured = entry.get("locations")
        if isinstance(structured, list):
            for item in structured:
                if not isinstance(item, dict) or item.get("hidden") is True:
                    continue
                location = _from_parts(
                    city=item.get("city"),
                    region=item.get("region"),
                    country=item.get("country"),
                    country_code=item.get("countryCode"),
                    remote=remote,
                )
                if location is not None and location.raw not in seen:
                    seen.add(location.raw)
                    results.append(location)

        if not results:
            location = _from_parts(
                city=entry.get("city"),
                region=entry.get("state"),
                country=entry.get("country"),
                country_code=None,
                remote=remote,
            )
            if location is not None:
                results.append(location)

        return results


def _from_parts(
    *,
    city: Any,
    region: Any,
    country: Any,
    country_code: Any,
    remote: bool,
) -> RawLocation | None:
    parts = [
        value.strip()
        for value in (city, region, country)
        if isinstance(value, str) and value.strip()
    ]
    if not parts:
        return None

    code: str | None = None
    if isinstance(country_code, str) and len(country_code) == 2:
        code = country_code.upper()
    elif isinstance(country, str):
        parsed = parse_location_string(country)
        code = parsed.country if parsed else None

    return RawLocation(
        raw=", ".join(parts),
        city=city.strip() if isinstance(city, str) and city.strip() else None,
        state=region.strip() if isinstance(region, str) and region.strip() else None,
        country=code,
        is_remote=remote,
    )


def _parse_date(value: Any) -> dt.datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)
