"""Sitemap discovery: finding a company's job detail pages without guessing.

Google for Jobs wants JSON-LD on the individual posting page, not the listing,
so the listing page alone is rarely enough. Sitemaps are how a site tells us
which pages exist, which makes this the polite way to enumerate them.
"""

from __future__ import annotations

import gzip
import re
from collections.abc import Callable
from xml.etree import ElementTree

from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.logging import get_logger

log = get_logger(__name__)

SITEMAP_NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}

#: Tried in order when robots.txt names no sitemap.
COMMON_SITEMAP_PATHS = (
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/sitemap-index.xml",
    "/sitemaps.xml",
)

#: Careers landing pages, for sites with no sitemap at all. A JobPosting is
#: sometimes embedded directly here, and links out to detail pages.
COMMON_CAREERS_PATHS = (
    "/careers",
    "/careers/",
    "/jobs",
    "/jobs/",
    "/careers/openings",
    "/careers/jobs",
    "/company/careers",
    "/about/careers",
    "/join-us",
    "/work-with-us",
)

#: A job posting lives under a job *path segment* -- "/careers/backend-engineer",
#: not "/guide/role-of-qa-in-devops". Matching a hyphen instead of a slash here
#: was worth a lot of blog posts and no jobs: content-marketing sites are full
#: of "/templates/job-confirmation-letter" and "/explore/career-in-support".
JOB_URL_PATTERN = re.compile(
    r"/(jobs?|careers?|openings?|positions?|vacanc(?:y|ies)|opportunit(?:y|ies))/[^/]",
    re.IGNORECASE,
)
#: Paths that are content, whatever else their URL says.
CONTENT_PATH_PATTERN = re.compile(
    r"/(blog|learn|guide|guides|resources?|glossary|templates?|news|press|pressrelease"
    r"|case-stud(?:y|ies)|webinars?|ebooks?|events?|academy|docs?|support|help)/",
    re.IGNORECASE,
)
#: Sitemaps whose own URL suggests they hold jobs. Checked first so a site with
#: forty sitemaps does not spend its budget on the blog.
JOB_SITEMAP_PATTERN = re.compile(r"(job|career|opening|position|vacanc)", re.IGNORECASE)
#: When no child sitemap is named for jobs, try only this many of the rest.
GENERIC_SITEMAP_BUDGET = 3


def looks_like_a_job_url(url: str) -> bool:
    if CONTENT_PATH_PATTERN.search(url) or not JOB_URL_PATTERN.search(url):
        return False
    # Listing and category pages are not postings.
    tail = url.rstrip("/").rsplit("/", 1)[-1].lower()
    return tail not in {
        "jobs",
        "job",
        "careers",
        "career",
        "openings",
        "opening",
        "positions",
        "position",
        "roles",
        "role",
        "home",
        "index",
        "open-positions",
        "current-openings",
        "all-jobs",
    }


def _parse_xml(body: bytes) -> ElementTree.Element | None:
    if body[:2] == b"\x1f\x8b":  # gzip magic
        try:
            body = gzip.decompress(body)
        except (OSError, EOFError):
            return None
    try:
        return ElementTree.fromstring(body)
    except ElementTree.ParseError:
        return None


def _child_text(element: ElementTree.Element, tag: str) -> str | None:
    found = element.find(f"sm:{tag}", SITEMAP_NS)
    if found is None or found.text is None:
        # Some sitemaps omit the namespace entirely.
        found = element.find(tag)
    if found is None or found.text is None:
        return None
    return found.text.strip() or None


async def fetch_sitemap_urls(
    client: CrawlClient,
    sitemap_url: str,
    *,
    max_urls: int,
    predicate: Callable[[str], bool] | None = None,
    max_child_sitemaps: int = 12,
    _depth: int = 0,
) -> list[str]:
    """URLs from a sitemap, following sitemap indexes.

    Bounded on purpose: a large site's sitemap tree can hold hundreds of
    thousands of URLs, and we want the job pages, not the catalogue.

    ``predicate`` filters *during* the walk rather than after it. That
    distinction is the whole ballgame: a marketing site's first sitemap is
    usually press releases, so filtering afterwards spends the entire budget on
    them and returns nothing.
    """
    if _depth > 2 or max_urls <= 0:
        return []

    try:
        body = await client.get_bytes(sitemap_url)
    except CrawlError as exc:
        log.debug("sitemap.unreachable", url=sitemap_url, error=str(exc))
        return []

    root = _parse_xml(body)
    if root is None:
        return []

    tag = root.tag.rsplit("}", 1)[-1].lower()

    if tag == "sitemapindex":
        children = [
            location
            for element in root.iter()
            if element.tag.rsplit("}", 1)[-1].lower() == "sitemap"
            and (location := _child_text(element, "loc")) is not None
        ]
        # Only walk sitemaps that plausibly hold jobs. A marketing site's
        # sitemap index is mostly blog shards, and walking them costs dozens of
        # requests to find nothing -- razorpay.com alone has 25.
        named = [url for url in children if JOB_SITEMAP_PATTERN.search(url)]
        generic = [url for url in children if not JOB_SITEMAP_PATTERN.search(url)]
        generic.sort(key=len)
        candidates = named[:max_child_sitemaps] or generic[:GENERIC_SITEMAP_BUDGET]

        collected: list[str] = []
        for child in candidates:
            collected += await fetch_sitemap_urls(
                client,
                child,
                max_urls=max_urls - len(collected),
                predicate=predicate,
                max_child_sitemaps=max_child_sitemaps,
                _depth=_depth + 1,
            )
            if len(collected) >= max_urls:
                break
        return collected[:max_urls]

    urls: list[str] = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1].lower() != "url":
            continue
        location = _child_text(element, "loc")
        if location is None or (predicate is not None and not predicate(location)):
            continue
        urls.append(location)
        if len(urls) >= max_urls:
            break
    return urls


async def discover_job_urls(
    client: CrawlClient,
    origin: str,
    *,
    max_urls: int = 40,
) -> tuple[list[str], list[str]]:
    """Find a company's job detail pages.

    Returns ``(job_urls, careers_pages)``. The careers pages are fetched too:
    smaller companies put a single JobPosting or an ItemList on the landing
    page and have no per-job URLs at all.
    """
    sitemaps: list[str] = []
    rules = await client.robots_rules(origin)
    if rules is not None and rules.sitemaps:
        sitemaps.extend(rules.sitemaps)
    sitemaps.extend(f"{origin}{path}" for path in COMMON_SITEMAP_PATHS)

    job_urls: list[str] = []
    seen: set[str] = set()
    for sitemap_url in sitemaps[:6]:
        if len(job_urls) >= max_urls:
            break
        for url in await fetch_sitemap_urls(
            client,
            sitemap_url,
            max_urls=max_urls - len(job_urls),
            predicate=looks_like_a_job_url,
        ):
            if url in seen:
                continue
            seen.add(url)
            job_urls.append(url)
        if job_urls:
            # One productive sitemap is enough; do not walk the rest.
            break

    careers_pages = [f"{origin}{path}" for path in COMMON_CAREERS_PATHS[:4]]
    return job_urls, careers_pages
