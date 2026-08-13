"""Lever public postings API.

    https://api.lever.co/v0/postings/{company}?mode=json

Returns a flat array of postings. Lever gives us ``workplaceType`` directly,
which is the cleanest remote/hybrid/onsite signal any Tier 1 source provides.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from typing import Any

from hiringmap.enums import EmploymentType, JobSource, WorkMode
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.locations import parse_location_string
from hiringmap.ingest.types import RawCompany, RawJob
from hiringmap.logging import get_logger

log = get_logger(__name__)

API_ROOT = "https://api.lever.co/v0/postings"

_COMMITMENT_TO_EMPLOYMENT: dict[str, EmploymentType] = {
    "full-time": EmploymentType.FULL_TIME,
    "fulltime": EmploymentType.FULL_TIME,
    "part-time": EmploymentType.PART_TIME,
    "parttime": EmploymentType.PART_TIME,
    "contract": EmploymentType.CONTRACT,
    "contractor": EmploymentType.CONTRACT,
    "temporary": EmploymentType.TEMPORARY,
    "intern": EmploymentType.INTERNSHIP,
    "internship": EmploymentType.INTERNSHIP,
}

_WORKPLACE_TO_MODE: dict[str, WorkMode] = {
    "remote": WorkMode.REMOTE,
    "hybrid": WorkMode.HYBRID,
    "on-site": WorkMode.ONSITE,
    "onsite": WorkMode.ONSITE,
    "unspecified": WorkMode.ONSITE,
}


class LeverAdapter:
    name = "lever"
    source = JobSource.LEVER
    priority = 30

    def __init__(self, client: CrawlClient, target: str) -> None:
        self.target = target
        self._client = client

    @property
    def postings_url(self) -> str:
        return f"{API_ROOT}/{self.target}"

    async def discover(self) -> AsyncIterator[RawJob]:
        payload = await self._client.get_json(self.postings_url, params={"mode": "json"})
        if not isinstance(payload, list):
            raise CrawlError(f"lever board {self.target!r} did not return an array")

        # Lever exposes no company display name, so derive it from the token
        # and let a higher-priority source correct it later.
        company = RawCompany(
            name=self.target.replace("-", " ").title(),
            careers_url=f"https://jobs.lever.co/{self.target}",
        )

        for entry in payload:
            if not isinstance(entry, dict):
                continue
            job = self._to_raw_job(entry, company)
            if job is not None:
                yield job

    def _to_raw_job(self, entry: dict[str, Any], company: RawCompany) -> RawJob | None:
        title = entry.get("text")
        if not isinstance(title, str):
            return None

        apply_url = entry.get("applyUrl") or entry.get("hostedUrl")
        hosted_url = entry.get("hostedUrl") or apply_url
        if not isinstance(apply_url, str) or not isinstance(hosted_url, str):
            return None

        categories = entry.get("categories")
        categories = categories if isinstance(categories, dict) else {}

        work_mode: WorkMode | None = None
        workplace = entry.get("workplaceType")
        if isinstance(workplace, str):
            work_mode = _WORKPLACE_TO_MODE.get(workplace.strip().lower())

        raw_locations: list[str] = []
        primary = categories.get("location")
        if isinstance(primary, str) and primary.strip():
            raw_locations.append(primary)
        extra = categories.get("allLocations")
        if isinstance(extra, list):
            raw_locations.extend(item for item in extra if isinstance(item, str))

        locations = []
        seen: set[str] = set()
        for text in raw_locations:
            parsed = parse_location_string(text)
            if parsed is not None and parsed.raw not in seen:
                seen.add(parsed.raw)
                locations.append(parsed)

        employment_type: EmploymentType | None = None
        commitment = categories.get("commitment")
        if isinstance(commitment, str):
            employment_type = _COMMITMENT_TO_EMPLOYMENT.get(commitment.strip().lower())

        department = categories.get("department") or categories.get("team")

        return RawJob(
            source=self.source,
            company=company,
            title=title.strip(),
            apply_url=apply_url,
            source_url=hosted_url,
            source_job_id=str(entry["id"]) if isinstance(entry.get("id"), str) else None,
            locations=locations,
            description_text=_plain_description(entry),
            employment_type=employment_type,
            work_mode=work_mode,
            posted_at=_parse_created_at(entry.get("createdAt")),
            department=department if isinstance(department, str) else None,
        )


def _plain_description(entry: dict[str, Any]) -> str | None:
    for key in ("descriptionPlain", "description"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _parse_created_at(value: Any) -> dt.datetime | None:
    """Lever sends epoch milliseconds."""
    if not isinstance(value, int | float):
        return None
    try:
        return dt.datetime.fromtimestamp(value / 1000, tz=dt.UTC)
    except (OverflowError, OSError, ValueError):
        return None
