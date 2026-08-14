"""Shared ingestion fixtures. Every HTTP call in these tests is mocked."""

from __future__ import annotations

import json
import pathlib
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
import respx

from hiringmap.config import Settings
from hiringmap.ingest.client import CrawlClient

FIXTURES = pathlib.Path(__file__).parent / "fixtures"

DEFAULT_ROBOTS = "User-agent: *\nAllow: /\n"


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class RobotsControl:
    """Per-host robots.txt for tests.

    A single respx route handles every ``/robots.txt`` and consults this,
    because respx matches routes in registration order -- a catch-all
    registered by a fixture would otherwise shadow anything a test adds later.
    """

    def __init__(self) -> None:
        self._bodies: dict[str, str | None] = {}
        self._statuses: dict[str, int] = {}
        self.calls: Counter[str] = Counter()

    def set(self, host: str, body: str | None) -> None:
        """``None`` means the host serves a 404, i.e. no robots.txt at all."""
        self._bodies[host] = body

    def set_status(self, host: str, status: int) -> None:
        """Serve a bare status code, for the 5xx path."""
        self._statuses[host] = status

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        self.calls[host] += 1
        if host in self._statuses:
            return httpx.Response(self._statuses[host])
        if host in self._bodies:
            body = self._bodies[host]
            if body is None:
                return httpx.Response(404)
            return httpx.Response(200, text=body)
        return httpx.Response(200, text=DEFAULT_ROBOTS)


@pytest.fixture
def crawl_settings() -> Settings:
    """Settings tuned for tests: no waiting, few retries to sit through."""
    return Settings(
        environment="ci",
        crawl_user_agent="HiringMapBot/test",
        crawl_contact_url="https://hiringmap.example/bot",
        # 1000 req/s: the limiter has its own unit tests, and every other test
        # would otherwise pay a second per request.
        crawl_default_rate_limit_per_sec=1000.0,
        crawl_timeout_seconds=5,
        crawl_max_retries=2,
        crawl_respect_robots=True,
        # Blanked explicitly. Settings reads the developer's .env, so without
        # this a test run would pick up real credentials and could spend real
        # API credits against a live endpoint.
        jsearch_api_key="",
        anthropic_api_key="",
        adzuna_app_key="",
        jooble_api_key="",
    )


@pytest.fixture
def robots() -> RobotsControl:
    return RobotsControl()


@pytest.fixture
def mock_http(robots: RobotsControl) -> Iterator[respx.MockRouter]:
    """respx router that serves robots.txt for every host.

    Every host needs one because the crawl client checks before every request
    -- which is exactly the behaviour we want to be unable to forget.
    """
    with respx.mock(assert_all_called=False) as router:
        router.get(path="/robots.txt").mock(side_effect=robots.handle)
        yield router


@pytest.fixture
async def client(
    crawl_settings: Settings, mock_http: respx.MockRouter
) -> AsyncIterator[CrawlClient]:
    crawl_client = CrawlClient(crawl_settings)
    try:
        yield crawl_client
    finally:
        await crawl_client.aclose()
