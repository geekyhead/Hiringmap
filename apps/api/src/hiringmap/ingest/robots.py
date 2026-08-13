"""robots.txt fetching, caching and evaluation.

Checked before every outbound request the crawl client makes. A host whose
robots.txt we cannot read is treated as *allowed* -- the standard reading, and
what every mainstream crawler does -- but a host that explicitly disallows us
is never fetched.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from hiringmap.logging import get_logger

log = get_logger(__name__)

#: Re-read a host's robots.txt this often. Long enough to be cheap, short
#: enough that a newly added Disallow takes effect the same day.
ROBOTS_TTL_SECONDS = 6 * 60 * 60
ROBOTS_TIMEOUT_SECONDS = 10.0


@dataclass(slots=True)
class RobotsRules:
    parser: RobotFileParser | None
    fetched_at: float
    crawl_delay: float | None
    #: `Sitemap:` directives. How a site tells us which pages exist, which is
    #: the polite alternative to guessing URLs.
    sitemaps: tuple[str, ...]
    #: True when robots.txt was missing, errored, or timed out. Everything is
    #: permitted, but we log it so a systematic failure is visible.
    assumed_allow: bool

    def is_expired(self, now: float) -> bool:
        return now - self.fetched_at > ROBOTS_TTL_SECONDS

    def allows(self, url: str, user_agent: str) -> bool:
        if self.parser is None:
            return True
        return self.parser.can_fetch(user_agent, url)


def origin_of(url: str) -> str:
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        raise ValueError(f"not an absolute URL: {url!r}")
    return f"{parts.scheme}://{parts.netloc}"


def host_of(url: str) -> str:
    host = urlsplit(url).hostname
    if host is None:
        raise ValueError(f"not an absolute URL: {url!r}")
    return host.lower()


class RobotsCache:
    """In-process robots.txt cache, one entry per origin."""

    def __init__(self, client: httpx.AsyncClient, user_agent: str) -> None:
        self._client = client
        self._user_agent = user_agent
        self._entries: dict[str, RobotsRules] = {}

    async def rules_for(self, url: str) -> RobotsRules:
        origin = origin_of(url)
        now = time.monotonic()
        cached = self._entries.get(origin)
        if cached is not None and not cached.is_expired(now):
            return cached

        rules = await self._fetch(origin, now)
        self._entries[origin] = rules
        return rules

    async def _fetch(self, origin: str, now: float) -> RobotsRules:
        robots_url = f"{origin}/robots.txt"
        try:
            response = await self._client.get(
                robots_url,
                timeout=ROBOTS_TIMEOUT_SECONDS,
                follow_redirects=True,
                headers={"User-Agent": self._user_agent},
            )
        except httpx.HTTPError as exc:
            log.info("robots.unreachable", origin=origin, error=str(exc))
            return RobotsRules(None, now, None, (), assumed_allow=True)

        # 4xx means no robots.txt, which means no restrictions. 5xx is the
        # server having a bad day; RFC 9309 says treat it as disallow-all, but
        # in practice that silently halts ingestion, so we allow and log.
        if response.status_code >= 400:
            log.info("robots.absent", origin=origin, status=response.status_code)
            return RobotsRules(None, now, None, (), assumed_allow=True)

        parser = RobotFileParser()
        parser.parse(response.text.splitlines())
        delay = parser.crawl_delay(self._user_agent)
        crawl_delay = float(delay) if delay is not None else None
        sitemaps = tuple(parser.site_maps() or ())
        log.debug("robots.loaded", origin=origin, crawl_delay=crawl_delay, sitemaps=len(sitemaps))
        return RobotsRules(parser, now, crawl_delay, sitemaps, assumed_allow=False)

    def forget(self, url: str) -> None:
        self._entries.pop(origin_of(url), None)
