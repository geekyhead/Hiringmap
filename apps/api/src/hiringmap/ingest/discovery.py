"""Deriving a company's ATS board from its careers page.

Guessing board tokens has a hit rate around five percent: you try `razorpay`,
`razorpay-inc`, `razorpayx` against six vendors and mostly collect 404s. It
does not scale to "every company", and it never finds the ones whose token
bears no resemblance to their name.

Companies tell us the answer themselves. A careers page either redirects to the
ATS or links to it, so following one domain yields the exact provider and token
with no guessing at all. Domains are also far easier to come by than tokens --
a list of company websites is public knowledge.

    razorpay.com/careers -> https://jobs.lever.co/razorpay -> ("lever", "razorpay")

Everything goes through CrawlClient, so robots and rate limits apply as usual.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.logging import get_logger

log = get_logger(__name__)

#: Where a careers link usually lives. Ordered by how often it pays off.
CAREERS_PATHS = ("/careers", "/careers/", "/jobs", "/about/careers", "/company/careers", "/")

#: One pattern per adapter. The capture group is the board token.
#:
#: Greenhouse has three hostnames in the wild (the original, the EU region and
#: the newer job-boards one) and they all resolve to the same board token.
BOARD_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "greenhouse": (
        re.compile(r"boards\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)"),
        re.compile(r"job-boards\.greenhouse\.io/([A-Za-z0-9_-]+)"),
        re.compile(r"boards\.eu\.greenhouse\.io/([A-Za-z0-9_-]+)"),
        re.compile(r"api\.greenhouse\.io/v1/boards/([A-Za-z0-9_-]+)"),
    ),
    "lever": (
        re.compile(r"jobs\.lever\.co/([A-Za-z0-9_-]+)"),
        re.compile(r"api\.lever\.co/v0/postings/([A-Za-z0-9_-]+)"),
    ),
    "ashby": (
        re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9_.-]+)"),
        re.compile(r"api\.ashbyhq\.com/posting-api/job-board/([A-Za-z0-9_.-]+)"),
    ),
    "workable": (
        re.compile(r"apply\.workable\.com/(?:api/v1/widget/accounts/)?([A-Za-z0-9_-]+)"),
        re.compile(r"([A-Za-z0-9_-]+)\.workable\.com"),
    ),
    "recruitee": (re.compile(r"([A-Za-z0-9_-]+)\.recruitee\.com"),),
    "personio": (re.compile(r"([A-Za-z0-9_-]+)\.jobs\.personio\.de"),),
    # Workday needs three parts, so the token it yields is "tenant:wd:site".
    "workday": (
        re.compile(
            r"([A-Za-z0-9_-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)"
        ),
    ),
}

#: Words that are a path segment rather than a company.
#:
#: Vendor names are deliberately absent. Every pattern is already anchored to
#: that vendor's job-board host, so `personio.jobs.personio.de` is Personio's
#: own board and worth having -- filtering the name would only lose it.
NOT_A_TOKEN = frozenset(
    {
        "www",
        "api",
        "apply",
        "jobs",
        "job",
        "boards",
        "board",
        "embed",
        "j",
        "careers",
        "career",
        "app",
        "static",
        "assets",
        "cdn",
        "help",
        "support",
        "search",
        "login",
        "signup",
    }
)


@dataclass(frozen=True, slots=True)
class BoardMatch:
    provider: str
    token: str
    #: Where we saw it, for auditing a wrong guess.
    found_on: str


def extract_boards(html: str, source_url: str) -> list[BoardMatch]:
    """Every ATS board referenced by a page, deduplicated."""
    found: dict[tuple[str, str], BoardMatch] = {}
    for provider, patterns in BOARD_PATTERNS.items():
        for pattern in patterns:
            for match in pattern.finditer(html):
                if provider == "workday":
                    if len(match.groups()) < 3:
                        continue
                    token = ":".join(part.strip() for part in match.groups()[:3])
                else:
                    token = match.group(1).strip().strip(".-_")
                first = token.split(":", 1)[0].lower()
                if not token or first in NOT_A_TOKEN or len(token) < 2:
                    continue
                found.setdefault((provider, token), BoardMatch(provider, token, source_url))
    return list(found.values())


class BoardDiscovery:
    """Finds the ATS behind a company's careers page."""

    def __init__(self, client: CrawlClient, *, max_pages_per_domain: int = 3) -> None:
        self._client = client
        self._max_pages = max_pages_per_domain

    async def for_domain(self, domain: str) -> list[BoardMatch]:
        host = (
            domain.strip()
            .lower()
            .removeprefix("https://")
            .removeprefix("http://")
            .removeprefix("www.")
            .rstrip("/")
        )
        if not host or "." not in host:
            return []

        pages = 0
        for path in CAREERS_PATHS:
            if pages >= self._max_pages:
                break
            url = f"https://{host}{path}"
            try:
                response = await self._client.request("GET", url)
            except CrawlError:
                continue
            pages += 1

            # A redirect straight onto the ATS is the cleanest possible signal,
            # so check the final URL before bothering with the body.
            landed = str(response.url)
            matches = extract_boards(landed, landed)
            if not matches:
                matches = extract_boards(response.text, url)

            if matches:
                log.info(
                    "discovery.found",
                    domain=host,
                    boards=[f"{m.provider}:{m.token}" for m in matches],
                )
                return matches

        log.debug("discovery.none", domain=host, pages=pages)
        return []


def merge_into_boards(
    existing: dict[str, list[str]], matches: list[BoardMatch]
) -> dict[str, list[str]]:
    """Fold discovered tokens into a boards.yaml mapping, preserving order."""
    merged = {provider: list(tokens) for provider, tokens in existing.items()}
    for match in matches:
        bucket = merged.setdefault(match.provider, [])
        if match.token not in bucket:
            bucket.append(match.token)
    return merged


def domain_of(url: str) -> str | None:
    host = urlsplit(url if "://" in url else f"https://{url}").hostname
    return host.removeprefix("www.") if host else None
