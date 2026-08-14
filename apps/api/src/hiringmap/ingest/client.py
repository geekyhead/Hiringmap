"""The one outbound HTTP client.

Every request the ingestion pipeline makes goes through here. Adapters are
handed a ``CrawlClient`` and have no other way to reach the network, which is
what keeps robots compliance, rate limiting and identification from being
things each adapter has to remember.

Enforced here and nowhere else:
  - robots.txt, per origin, cached
  - one request per host per second by default, slower if robots asks
  - a User-Agent naming us with a reachable contact URL
  - connect/read timeouts
  - retry with exponential backoff and jitter, on transient failures only
  - Retry-After, when a server sends one
"""

from __future__ import annotations

import asyncio
import random
from types import TracebackType
from typing import Any, Self

import httpx

from hiringmap.config import Settings, get_settings
from hiringmap.ingest.ratelimit import HostRateLimiter
from hiringmap.ingest.robots import RobotsCache, RobotsRules, host_of, origin_of
from hiringmap.logging import get_logger

log = get_logger(__name__)

#: Statuses worth trying again. 429 and 5xx are the server asking for patience;
#: 408 is a timeout it noticed before we did.
RETRYABLE_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})
#: Never wait longer than this for a Retry-After, however large the header.
MAX_RETRY_AFTER_SECONDS = 120.0


class QuotaExhaustedError(Exception):
    """A metered source has no calls left on the plan.

    Distinct from CrawlError because retrying is pointless and so is every
    remaining target: the allowance is gone until the plan resets. The runner
    abandons the rest of the run rather than grinding through queries that
    cannot succeed.
    """


class CrawlError(Exception):
    """Base for every failure the crawl client raises."""


class RobotsDisallowedError(CrawlError):
    def __init__(self, url: str) -> None:
        super().__init__(f"robots.txt disallows {url}")
        self.url = url


class CrawlHTTPError(CrawlError):
    def __init__(self, url: str, status_code: int, body_preview: str = "") -> None:
        super().__init__(f"{status_code} from {url}")
        self.url = url
        self.status_code = status_code
        self.body_preview = body_preview


class CrawlTimeoutError(CrawlError):
    def __init__(self, url: str, attempts: int) -> None:
        super().__init__(f"timed out fetching {url} after {attempts} attempts")
        self.url = url
        self.attempts = attempts


class CrawlClient:
    """Polite async HTTP. Construct via ``async with`` so the pool is closed."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        # Refuses to run deployed with a placeholder contact URL.
        self._settings.check_crawl_identity()

        self._user_agent = self._settings.crawl_user_agent_header
        timeout = httpx.Timeout(
            timeout=float(self._settings.crawl_timeout_seconds),
            connect=min(10.0, float(self._settings.crawl_timeout_seconds)),
        )
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers={
                "User-Agent": self._user_agent,
                "Accept-Encoding": "gzip, deflate",
            },
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
            transport=transport,
        )
        self._licensed_origins = self._settings.licensed_api_origins
        self._limiter = HostRateLimiter(self._settings.crawl_default_rate_limit_per_sec)
        self._robots = RobotsCache(self._client, self._user_agent)
        self._request_count = 0

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    @property
    def request_count(self) -> int:
        return self._request_count

    @property
    def user_agent(self) -> str:
        return self._user_agent

    def set_host_rate_limit(self, host: str, requests_per_second: float) -> None:
        """Slow a specific host down. Cannot speed one up past the default."""
        self._limiter.set_host_interval(host, 1.0 / requests_per_second)

    async def _check_robots(self, url: str) -> None:
        if not self._settings.crawl_respect_robots:
            log.warning("crawl.robots_disabled", url=url)
            return
        # A paid API is not a crawl target. See Settings.licensed_api_origins.
        if self._licensed_origins and origin_of(url) in self._licensed_origins:
            log.debug("crawl.licensed_api", url=url)
            return
        rules = await self._robots.rules_for(url)
        if rules.crawl_delay is not None:
            self._limiter.set_host_interval(host_of(url), rules.crawl_delay)
        if not rules.allows(url, self._user_agent):
            raise RobotsDisallowedError(url)

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> float | None:
        raw = response.headers.get("Retry-After")
        if raw is None:
            return None
        try:
            return min(float(raw), MAX_RETRY_AFTER_SECONDS)
        except ValueError:
            # The date form. Not worth parsing; fall back to normal backoff.
            return None

    def _backoff_seconds(self, attempt: int) -> float:
        # Exponential with full jitter: 1s, 2s, 4s... randomized so a batch of
        # adapters failing together does not retry in lockstep.
        return random.uniform(0.0, min(2.0**attempt, 30.0))

    async def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        json_body: Any | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        await self._check_robots(url)
        host = host_of(url)
        attempts = self._settings.crawl_max_retries + 1
        last_status: int | None = None

        for attempt in range(attempts):
            waited = await self._limiter.acquire(host)
            self._request_count += 1
            try:
                response = await self._client.request(
                    method,
                    url,
                    params=params,
                    headers=headers,
                    json=json_body,
                    # Some endpoints are legitimately slow: a 20-page JSearch
                    # request takes the better part of a minute to assemble.
                    timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
                )
            except httpx.TimeoutException:
                log.warning("crawl.timeout", url=url, attempt=attempt + 1, of=attempts)
                if attempt == attempts - 1:
                    raise CrawlTimeoutError(url, attempts) from None
                await asyncio.sleep(self._backoff_seconds(attempt))
                continue
            except httpx.HTTPError as exc:
                log.warning("crawl.transport_error", url=url, attempt=attempt + 1, error=str(exc))
                if attempt == attempts - 1:
                    raise CrawlError(f"{type(exc).__name__} fetching {url}: {exc}") from exc
                await asyncio.sleep(self._backoff_seconds(attempt))
                continue

            last_status = response.status_code
            if response.status_code in RETRYABLE_STATUSES and attempt < attempts - 1:
                delay = self._retry_after_seconds(response) or self._backoff_seconds(attempt)
                log.warning(
                    "crawl.retrying",
                    url=url,
                    status=response.status_code,
                    attempt=attempt + 1,
                    sleeping=round(delay, 2),
                )
                await asyncio.sleep(delay)
                continue

            if response.status_code >= 400:
                raise CrawlHTTPError(url, response.status_code, response.text[:200])

            log.debug(
                "crawl.ok",
                url=url,
                status=response.status_code,
                bytes=len(response.content),
                rate_limit_wait=round(waited, 3),
            )
            return response

        raise CrawlHTTPError(url, last_status or 0, "exhausted retries")

    async def get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        merged = {"Accept": "application/json", **(headers or {})}
        response = await self.request("GET", url, params=params, headers=merged)
        try:
            return response.json()
        except ValueError as exc:
            raise CrawlError(f"invalid JSON from {url}: {exc}") from exc

    async def get_bytes(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> bytes:
        """Raw body. Sitemaps are frequently served gzipped as .xml.gz, which
        needs the bytes rather than a decoded string."""
        response = await self.request("GET", url, params=params, headers=headers)
        return response.content

    async def robots_rules(self, url: str) -> RobotsRules | None:
        """The cached robots.txt for a URL's origin, for callers that want the
        Sitemap directives. Returns None when robots checking is switched off."""
        if not self._settings.crawl_respect_robots:
            return None
        return await self._robots.rules_for(url)

    async def get_text(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> str:
        response = await self.request("GET", url, params=params, headers=headers)
        return response.text

    async def head_ok(self, url: str) -> bool:
        """Used by the dead-link checker. Never raises."""
        try:
            await self._check_robots(url)
        except (RobotsDisallowedError, ValueError):
            # Cannot verify politely, so make no claim about the link.
            return True
        try:
            host = host_of(url)
            await self._limiter.acquire(host)
            self._request_count += 1
            response = await self._client.head(url)
            if response.status_code == 405:
                response = await self._client.get(url)
            return response.status_code < 400
        except httpx.HTTPError:
            return False
