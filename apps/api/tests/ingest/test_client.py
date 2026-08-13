"""The crawl client is the one place politeness is enforced, so it gets the
most tests."""

from __future__ import annotations

import httpx
import pytest
import respx

from hiringmap.config import Settings
from hiringmap.ingest.client import (
    CrawlClient,
    CrawlHTTPError,
    CrawlTimeoutError,
    RobotsDisallowedError,
)
from tests.ingest.conftest import RobotsControl


async def test_user_agent_names_us_and_carries_a_contact_url(client: CrawlClient) -> None:
    assert "HiringMapBot" in client.user_agent
    assert "+https://" in client.user_agent, "a site owner must be able to reach us"


async def test_sends_the_user_agent_on_every_request(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    route = mock_http.get("https://example.test/data").respond(200, json={"ok": True})
    await client.get_json("https://example.test/data")
    assert route.calls.last.request.headers["User-Agent"] == client.user_agent


async def test_refuses_a_url_robots_disallows(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    robots.set("blocked.test", "User-agent: *\nDisallow: /private\n")
    forbidden = mock_http.get("https://blocked.test/private/jobs").respond(200, json=[])

    with pytest.raises(RobotsDisallowedError):
        await client.get_json("https://blocked.test/private/jobs")
    assert not forbidden.called, "the request must never leave the process"


async def test_allows_paths_robots_does_not_cover(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    robots.set("partly.test", "User-agent: *\nDisallow: /private\n")
    mock_http.get("https://partly.test/public/jobs").respond(200, json=[{"id": 1}])
    assert await client.get_json("https://partly.test/public/jobs") == [{"id": 1}]


async def test_missing_robots_txt_means_allowed(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    robots.set("norobots.test", None)
    mock_http.get("https://norobots.test/jobs").respond(200, json={"jobs": []})
    assert await client.get_json("https://norobots.test/jobs") == {"jobs": []}


async def test_unreachable_robots_txt_means_allowed(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    mock_http.get("https://flaky.test/robots.txt").mock(side_effect=httpx.ConnectError("no route"))
    mock_http.get("https://flaky.test/jobs").respond(200, json={"jobs": []})
    assert await client.get_json("https://flaky.test/jobs") == {"jobs": []}


async def test_robots_txt_is_fetched_once_per_origin(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    mock_http.get(url__startswith="https://cached.test/jobs").respond(200, json={})

    for index in range(3):
        await client.get_json(f"https://cached.test/jobs/{index}")

    assert robots.calls["cached.test"] == 1


async def test_robots_disabled_skips_the_check(
    crawl_settings: Settings, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    """The escape hatch exists, but it must be an explicit setting."""
    settings = crawl_settings.model_copy(update={"crawl_respect_robots": False})
    robots.set("blocked.test", "User-agent: *\nDisallow: /\n")
    mock_http.get("https://blocked.test/anything").respond(200, json={"ok": True})

    async with CrawlClient(settings) as client:
        assert await client.get_json("https://blocked.test/anything") == {"ok": True}


async def test_retries_a_500_then_succeeds(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    route = mock_http.get("https://flappy.test/jobs").mock(
        side_effect=[
            httpx.Response(500, text="boom"),
            httpx.Response(200, json={"jobs": [1]}),
        ]
    )
    assert await client.get_json("https://flappy.test/jobs") == {"jobs": [1]}
    assert route.call_count == 2


async def test_gives_up_after_max_retries(client: CrawlClient, mock_http: respx.MockRouter) -> None:
    route = mock_http.get("https://down.test/jobs").respond(503)
    with pytest.raises(CrawlHTTPError) as caught:
        await client.get_json("https://down.test/jobs")
    assert caught.value.status_code == 503
    # max_retries=2 in the test settings, so three attempts total.
    assert route.call_count == 3


async def test_does_not_retry_a_404(client: CrawlClient, mock_http: respx.MockRouter) -> None:
    """A missing board is an answer, not a transient failure."""
    route = mock_http.get("https://gone.test/jobs").respond(404)
    with pytest.raises(CrawlHTTPError) as caught:
        await client.get_json("https://gone.test/jobs")
    assert caught.value.status_code == 404
    assert route.call_count == 1


async def test_honours_retry_after(client: CrawlClient, mock_http: respx.MockRouter) -> None:
    route = mock_http.get("https://busy.test/jobs").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "0"}),
            httpx.Response(200, json={"ok": True}),
        ]
    )
    assert await client.get_json("https://busy.test/jobs") == {"ok": True}
    assert route.call_count == 2


async def test_timeout_is_retried_then_raised(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    route = mock_http.get("https://slow.test/jobs").mock(side_effect=httpx.ReadTimeout("too slow"))
    with pytest.raises(CrawlTimeoutError):
        await client.get_json("https://slow.test/jobs")
    assert route.call_count == 3


async def test_invalid_json_is_a_crawl_error(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    mock_http.get("https://html.test/jobs").respond(200, text="<html>not json</html>")
    with pytest.raises(Exception, match="invalid JSON"):
        await client.get_json("https://html.test/jobs")


async def test_crawl_delay_from_robots_slows_the_host(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    """A site asking us to slow down gets its way."""
    robots.set("polite.test", "User-agent: *\nAllow: /\nCrawl-delay: 5\n")
    mock_http.get("https://polite.test/jobs").respond(200, json={})
    await client.get_json("https://polite.test/jobs")

    # The limiter now spaces this host at 5s. Assert on the recorded interval
    # rather than sleeping through it.
    bucket = await client._limiter._bucket_for("polite.test")
    assert bucket.interval == 5.0


async def test_request_count_is_tracked(client: CrawlClient, mock_http: respx.MockRouter) -> None:
    mock_http.get(url__startswith="https://counted.test/").respond(200, json={})
    before = client.request_count
    await client.get_json("https://counted.test/a")
    await client.get_json("https://counted.test/b")
    assert client.request_count == before + 2


def test_refuses_to_start_deployed_with_a_placeholder_contact_url() -> None:
    """The check that stops us crawling the internet anonymously."""
    settings = Settings(
        environment="production",
        crawl_contact_url="https://hiringmap.example/bot",
        database_url="postgresql+asyncpg://u:p@localhost:5432/db",
    )
    with pytest.raises(RuntimeError, match="still a placeholder"):
        CrawlClient(settings)


def test_a_real_contact_url_is_accepted_in_production() -> None:
    settings = Settings(
        environment="production",
        crawl_contact_url="https://hiringmap.in/bot",
        database_url="postgresql+asyncpg://u:p@localhost:5432/db",
    )
    settings.check_crawl_identity()
    assert not settings.crawl_identity_is_placeholder
