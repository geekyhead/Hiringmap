"""Greenhouse public job board API.

    https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true

Documented, keyless, and explicitly published for job-board consumption. One
request returns the whole board including descriptions, so a board costs two
requests total: one for the company name, one for the jobs.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from typing import Any

from hiringmap.enums import JobSource
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.html import html_to_text
from hiringmap.ingest.locations import parse_location_string
from hiringmap.ingest.types import RawCompany, RawJob
from hiringmap.logging import get_logger

log = get_logger(__name__)

API_ROOT = "https://boards-api.greenhouse.io/v1/boards"


class GreenhouseAdapter:
    name = "greenhouse"
    source = JobSource.GREENHOUSE
    priority = 30

    def __init__(self, client: CrawlClient, target: str) -> None:
        self.target = target
        self._client = client

    @property
    def board_url(self) -> str:
        return f"{API_ROOT}/{self.target}"

    async def _company(self) -> RawCompany:
        """The board endpoint carries the display name; jobs alone do not."""
        try:
            payload = await self._client.get_json(self.board_url)
        except CrawlError as exc:
            log.info("greenhouse.board_metadata_failed", target=self.target, error=str(exc))
            return RawCompany(
                name=self.target, careers_url=f"https://boards.greenhouse.io/{self.target}"
            )

        name = payload.get("name") if isinstance(payload, dict) else None
        return RawCompany(
            name=str(name) if name else self.target,
            careers_url=f"https://boards.greenhouse.io/{self.target}",
        )

    async def discover(self) -> AsyncIterator[RawJob]:
        # Jobs first, name second. Most tokens in a discovery sweep do not
        # exist, and this way a dud costs one request instead of two.
        payload = await self._client.get_json(f"{self.board_url}/jobs", params={"content": "true"})

        jobs = payload.get("jobs") if isinstance(payload, dict) else None
        if not isinstance(jobs, list):
            raise CrawlError(f"greenhouse board {self.target!r} returned no jobs array")
        if not jobs:
            return

        company = await self._company()
        for entry in jobs:
            if not isinstance(entry, dict):
                continue
            job = self._to_raw_job(entry, company)
            if job is not None:
                yield job

    def _to_raw_job(self, entry: dict[str, Any], company: RawCompany) -> RawJob | None:
        title = entry.get("title")
        apply_url = entry.get("absolute_url")
        if not isinstance(title, str) or not isinstance(apply_url, str):
            return None

        # `offices` is the structured field and can list several; `location`
        # is a single free-text string. Prefer offices, fall back to location.
        raw_locations: list[str] = []
        offices = entry.get("offices")
        if isinstance(offices, list):
            raw_locations = [
                office["name"]
                for office in offices
                if isinstance(office, dict) and isinstance(office.get("name"), str)
            ]
        if not raw_locations:
            location = entry.get("location")
            if isinstance(location, dict) and isinstance(location.get("name"), str):
                raw_locations = [location["name"]]

        locations = [
            parsed for text in raw_locations if (parsed := parse_location_string(text)) is not None
        ]

        departments = entry.get("departments")
        department: str | None = None
        if isinstance(departments, list):
            named = [
                d["name"]
                for d in departments
                if isinstance(d, dict) and isinstance(d.get("name"), str)
            ]
            department = named[0] if named else None

        return RawJob(
            source=self.source,
            company=company,
            title=title.strip(),
            apply_url=apply_url,
            source_url=apply_url,
            source_job_id=str(entry.get("id")) if entry.get("id") is not None else None,
            locations=locations,
            description_text=html_to_text(entry.get("content")),
            posted_at=_parse_timestamp(entry),
            department=department,
        )


def _parse_timestamp(entry: dict[str, Any]) -> dt.datetime | None:
    """Prefer when the post went live over when it was last edited."""
    for key in ("first_published", "updated_at"):
        value = entry.get(key)
        if isinstance(value, str):
            try:
                parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                continue
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)
    return None
