"""Tier 2: schema.org JobPosting on a company's own careers pages.

The highest-leverage generic adapter, for two reasons. It reaches companies
running their own careers site rather than a hosted ATS, which is most of the
long tail. And its postings usually carry a full postal address, so they geocode
to a locality instead of a city centroid -- the ATS boards almost never do.

Fully robots-compliant and rate limited, because everything goes through
CrawlClient. Bounded per company: sitemap discovery is capped, and pages that
turn out to hold no JobPosting stop the crawl early rather than walking a site.

Target is a bare domain, e.g. ``razorpay.com``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from hiringmap.enums import JobSource
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.jsonld import (
    find_job_postings,
    iter_json_ld,
    parse_datetime,
    parse_employment_type,
    parse_identifier,
    parse_locations,
    parse_organization,
    parse_salary,
)
from hiringmap.ingest.sitemap import discover_job_urls
from hiringmap.ingest.types import RawCompany, RawJob
from hiringmap.logging import get_logger

log = get_logger(__name__)

#: Per-company page budget. A careers site with 500 openings is not worth 500
#: sequential requests at one per second on the first pass.
MAX_JOB_PAGES = 40
#: Give up on a domain after this many consecutive pages with no JobPosting.
#: Most sites either have the markup everywhere or nowhere.
BARREN_PAGE_LIMIT = 8
#: Give up after this many fetch failures. A site that times out once will
#: usually time out on every page, and each timeout costs the full retry
#: budget -- one unreachable domain was spending four minutes.
FETCH_FAILURE_LIMIT = 3


class JsonLdCareersAdapter:
    name = "jsonld_careers"
    source = JobSource.JSONLD_CAREERS
    priority = 20

    def __init__(
        self,
        client: CrawlClient,
        target: str,
        *,
        max_job_pages: int = MAX_JOB_PAGES,
    ) -> None:
        self.target = target.strip().lower().removeprefix("https://").removeprefix("http://")
        self.target = self.target.removeprefix("www.").rstrip("/")
        self._client = client
        self._max_job_pages = max_job_pages
        self.pages_fetched = 0
        self.fetch_failures = 0

    @property
    def origin(self) -> str:
        return f"https://{self.target}"

    async def discover(self) -> AsyncIterator[RawJob]:
        job_urls, careers_pages = await discover_job_urls(
            self._client, self.origin, max_urls=self._max_job_pages
        )

        # Careers landing pages first: on a small site that is where the whole
        # list lives, and it costs four requests to find out.
        seen_urls: set[str] = set()
        barren = 0
        for url in [*careers_pages, *job_urls]:
            if url in seen_urls or self.pages_fetched >= self._max_job_pages + len(careers_pages):
                continue
            seen_urls.add(url)

            if self.fetch_failures >= FETCH_FAILURE_LIMIT:
                log.debug("jsonld.abandoned", domain=self.target, failures=self.fetch_failures)
                return

            postings = await self._postings_on(url)
            if not postings:
                barren += 1
                if barren >= BARREN_PAGE_LIMIT and not seen_urls & set(job_urls):
                    log.debug("jsonld.no_markup", domain=self.target, pages=self.pages_fetched)
                    return
                continue
            barren = 0

            for posting in postings:
                job = self._to_raw_job(posting, url)
                if job is not None:
                    yield job

    async def _postings_on(self, url: str) -> list[dict[str, Any]]:
        try:
            html = await self._client.get_text(url)
        except CrawlError as exc:
            self.fetch_failures += 1
            log.debug("jsonld.page_failed", url=url, error=str(exc))
            return []
        self.pages_fetched += 1
        return find_job_postings(iter_json_ld(html))

    def _to_raw_job(self, posting: dict[str, Any], page_url: str) -> RawJob | None:
        title = posting.get("title")
        if not isinstance(title, str) or not title.strip():
            return None

        name, website, logo = parse_organization(posting)
        company = RawCompany(
            name=(name or self.target).strip(),
            website=website or self.origin,
            careers_url=f"{self.origin}/careers",
            logo_url=logo,
        )

        locations, is_remote = parse_locations(posting)
        apply_url = posting.get("url")
        if not isinstance(apply_url, str) or not apply_url.startswith("http"):
            apply_url = page_url

        description = posting.get("description")
        return RawJob(
            source=self.source,
            company=company,
            title=" ".join(title.split()),
            apply_url=apply_url,
            source_url=page_url,
            source_job_id=parse_identifier(posting),
            locations=locations,
            description_text=description if isinstance(description, str) else None,
            employment_type=parse_employment_type(posting.get("employmentType")),
            work_mode=None if not is_remote else _remote_mode(locations),
            salary=parse_salary(posting.get("baseSalary")),
            posted_at=parse_datetime(posting.get("datePosted")),
            department=_department(posting),
        )


def _remote_mode(locations: list[Any]) -> Any:
    from hiringmap.enums import WorkMode

    # TELECOMMUTE alongside a real office is hybrid in all but name, and the
    # pipeline needs the distinction to decide whether to place a pin.
    has_office = any(getattr(location, "city", None) for location in locations)
    return WorkMode.HYBRID if has_office else WorkMode.REMOTE


def _department(posting: dict[str, Any]) -> str | None:
    for key in ("occupationalCategory", "industry", "jobBenefits"):
        value = posting.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:120]
    return None
