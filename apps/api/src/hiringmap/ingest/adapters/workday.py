"""Workday public careers API.

    POST https://{tenant}.wd{n}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs

The endpoint Workday's own careers UI calls. Tenants' robots.txt allow it (they
disallow only ``/refreshFacet/``), and it is paginated with an explicit total.

Worth having despite being the fiddliest adapter: Workday is what large
enterprises run, and large enterprises are where the job volume is. Most of the
Indian GCCs of global firms are on it.

Target format is ``tenant:wd:site`` -- for example ``browserstack:wd3:External``
-- because all three parts appear in the URL and none can be derived from the
others.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import AsyncIterator
from typing import Any

from hiringmap.enums import JobSource
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.locations import parse_location_string
from hiringmap.ingest.types import RawCompany, RawJob, RawLocation
from hiringmap.logging import get_logger

log = get_logger(__name__)

PAGE_SIZE = 20
#: Stop after this many pages. A tenant with 5,000 open roles is not worth
#: 250 sequential requests on the first pass.
MAX_PAGES = 25

#: Workday reports "Posted Today", "Posted 5 Days Ago", "Posted 30+ Days Ago".
_DAYS_AGO = re.compile(r"posted\s+(\d+)\+?\s*days?\s+ago", re.IGNORECASE)
#: What "30+ Days Ago" is worth. Past the 45-day hard TTL, so an ancient
#: posting is treated as ancient rather than as fresh-because-undated.
STALE_DAYS = 46


class WorkdayAdapter:
    name = "workday"
    source = JobSource.WORKDAY
    priority = 30

    def __init__(self, client: CrawlClient, target: str) -> None:
        parts = target.split(":")
        if len(parts) != 3 or not all(parts):
            raise ValueError(
                f"workday target must be 'tenant:wd:site', got {target!r} "
                "(for example 'browserstack:wd3:External')"
            )
        self.target = target
        self.tenant, self.wd, self.site = parts
        self._client = client

    @property
    def host(self) -> str:
        return f"https://{self.tenant}.{self.wd}.myworkdayjobs.com"

    @property
    def jobs_url(self) -> str:
        return f"{self.host}/wday/cxs/{self.tenant}/{self.site}/jobs"

    async def discover(self) -> AsyncIterator[RawJob]:
        company = RawCompany(
            name=self.tenant.replace("-", " ").title(),
            careers_url=f"{self.host}/{self.site}",
        )

        offset = 0
        seen = 0
        for _page in range(MAX_PAGES):
            payload = await self._fetch(offset)
            postings = payload.get("jobPostings")
            if not isinstance(postings, list) or not postings:
                return

            for entry in postings:
                if not isinstance(entry, dict):
                    continue
                job = self._to_raw_job(entry, company)
                if job is not None:
                    yield job

            seen += len(postings)
            total = payload.get("total")
            if not isinstance(total, int) or seen >= total:
                return
            offset += PAGE_SIZE

    async def _fetch(self, offset: int) -> dict[str, Any]:
        response = await self._client.request(
            "POST",
            self.jobs_url,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            json_body={"appliedFacets": {}, "limit": PAGE_SIZE, "offset": offset, "searchText": ""},
        )
        try:
            payload = response.json()
        except ValueError as exc:
            raise CrawlError(
                f"workday tenant {self.target!r} returned invalid JSON: {exc}"
            ) from exc
        if not isinstance(payload, dict):
            raise CrawlError(f"workday tenant {self.target!r} returned an unexpected shape")
        return payload

    def _to_raw_job(self, entry: dict[str, Any], company: RawCompany) -> RawJob | None:
        title = entry.get("title")
        path = entry.get("externalPath")
        if not isinstance(title, str) or not isinstance(path, str):
            return None

        apply_url = f"{self.host}/{self.site}{path}"
        # bulletFields is where the requisition id lands, e.g. "JR103591".
        bullets = entry.get("bulletFields")
        source_job_id = None
        if isinstance(bullets, list) and bullets and isinstance(bullets[0], str):
            source_job_id = bullets[0][:200]

        return RawJob(
            source=self.source,
            company=company,
            title=" ".join(title.split()),
            apply_url=apply_url,
            source_url=apply_url,
            source_job_id=source_job_id,
            locations=_locations(entry.get("locationsText")),
            posted_at=_posted_at(entry.get("postedOn")),
        )


def _locations(value: Any) -> list[RawLocation]:
    """Workday packs every location into one string.

    "Mumbai Remote" or "Bengaluru, Pune" or "2 Locations" -- the last of which
    carries no geography and is dropped rather than guessed at.
    """
    if not isinstance(value, str) or not value.strip():
        return []
    text = value.strip()
    if re.fullmatch(r"\d+\s+locations?", text, re.IGNORECASE):
        return []

    results: list[RawLocation] = []
    seen: set[str] = set()
    for chunk in re.split(r"\s*(?:,|;|\band\b)\s*", text):
        parsed = parse_location_string(chunk)
        if parsed is not None and parsed.raw not in seen:
            seen.add(parsed.raw)
            results.append(parsed)
    return results


def _posted_at(value: Any) -> dt.datetime | None:
    """Workday gives a relative phrase, not a date.

    "30+ Days Ago" is mapped past the hard TTL on purpose: leaving it null
    would make ``coalesce(posted_at, first_seen_at)`` treat a months-old
    requisition as posted today.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().lower()
    now = dt.datetime.now(dt.UTC)

    if "today" in text:
        return now
    if "yesterday" in text:
        return now - dt.timedelta(days=1)

    match = _DAYS_AGO.search(text)
    if match:
        days = int(match.group(1))
        if "+" in text and days >= 30:
            return now - dt.timedelta(days=STALE_DAYS)
        return now - dt.timedelta(days=min(days, STALE_DAYS))
    return None
