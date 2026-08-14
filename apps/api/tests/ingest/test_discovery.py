"""Deriving ATS boards from careers pages.

The counterpart to guessing tokens: these tests pin down the URL shapes we
recognise, because a missed pattern is a company that silently never appears
on the map.
"""

from __future__ import annotations

import pytest
import respx

from hiringmap.ingest.client import CrawlClient
from hiringmap.ingest.discovery import (
    BoardDiscovery,
    BoardMatch,
    domain_of,
    extract_boards,
    merge_into_boards,
)
from hiringmap.ingest.registry import ADAPTERS
from tests.ingest.conftest import RobotsControl


@pytest.mark.parametrize(
    ("html", "provider", "token"),
    [
        ('<a href="https://boards.greenhouse.io/razorpay">Jobs</a>', "greenhouse", "razorpay"),
        ('<a href="https://job-boards.greenhouse.io/postman">Jobs</a>', "greenhouse", "postman"),
        ('<a href="https://boards.eu.greenhouse.io/acme">Jobs</a>', "greenhouse", "acme"),
        (
            '<iframe src="https://boards.greenhouse.io/embed/job_board?for=zeta">',
            "greenhouse",
            "zeta",
        ),
        ('<a href="https://jobs.lever.co/meesho">Careers</a>', "lever", "meesho"),
        ('<a href="https://jobs.ashbyhq.com/sarvam">Open roles</a>', "ashby", "sarvam"),
        ('<a href="https://apply.workable.com/zego/">Apply</a>', "workable", "zego"),
        ('<a href="https://hygraph.recruitee.com/">Jobs</a>', "recruitee", "hygraph"),
        ('<a href="https://personio.jobs.personio.de/">Jobs</a>', "personio", "personio"),
    ],
)
def test_board_urls_are_recognised(html: str, provider: str, token: str) -> None:
    matches = extract_boards(html, "https://example.test/careers")
    assert BoardMatch(provider, token, "https://example.test/careers") in matches


def test_workday_yields_all_three_parts() -> None:
    """Workday needs tenant, data-centre and site; none can be derived."""
    html = '<a href="https://browserstack.wd3.myworkdayjobs.com/External">Careers</a>'
    matches = extract_boards(html, "https://browserstack.com/careers")
    assert [(m.provider, m.token) for m in matches] == [("workday", "browserstack:wd3:External")]


def test_workday_tolerates_a_locale_segment() -> None:
    html = '<a href="https://acme.wd1.myworkdayjobs.com/en-US/Careers">Jobs</a>'
    matches = extract_boards(html, "https://acme.test/careers")
    assert [(m.provider, m.token) for m in matches] == [("workday", "acme:wd1:Careers")]


def test_vendor_paths_are_not_mistaken_for_tokens() -> None:
    """`apply.workable.com/api/...` is a path, not a company."""
    html = '<script src="https://apply.workable.com/api/v1/widget/accounts/"></script>'
    assert extract_boards(html, "https://example.test") == []


def test_a_page_with_no_ats_yields_nothing() -> None:
    assert extract_boards("<html><body>We are hiring!</body></html>", "https://x.test") == []


def test_duplicate_links_collapse() -> None:
    html = (
        '<a href="https://jobs.lever.co/meesho">a</a><a href="https://jobs.lever.co/meesho">b</a>'
    )
    assert len(extract_boards(html, "https://x.test")) == 1


async def test_discovery_follows_a_careers_page(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    robots.set("acme.test", "User-agent: *\nAllow: /\n")
    mock_http.get("https://acme.test/careers").respond(
        200, html='<a href="https://jobs.lever.co/acme-inc">See roles</a>'
    )

    matches = await BoardDiscovery(client).for_domain("acme.test")
    assert [(m.provider, m.token) for m in matches] == [("lever", "acme-inc")]


async def test_discovery_reads_a_redirect_target(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    """A careers page that redirects straight onto the ATS is the cleanest
    signal there is, so it must be read before the body."""
    robots.set("acme.test", "User-agent: *\nAllow: /\n")
    robots.set("boards.greenhouse.io", "User-agent: *\nAllow: /\n")
    mock_http.get("https://acme.test/careers").respond(
        302, headers={"Location": "https://boards.greenhouse.io/acmeco"}
    )
    mock_http.get("https://boards.greenhouse.io/acmeco").respond(200, html="<html></html>")

    matches = await BoardDiscovery(client).for_domain("acme.test")
    assert [(m.provider, m.token) for m in matches] == [("greenhouse", "acmeco")]


async def test_discovery_normalises_the_domain(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    robots.set("acme.test", "User-agent: *\nAllow: /\n")
    mock_http.get("https://acme.test/careers").respond(
        200, html='<a href="https://jobs.ashbyhq.com/acme">roles</a>'
    )
    for raw in ("https://www.acme.test/", "www.acme.test", "ACME.TEST"):
        matches = await BoardDiscovery(client).for_domain(raw)
        assert [m.token for m in matches] == ["acme"]


async def test_discovery_is_bounded(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    """A site with no ATS must cost a few requests, not a crawl."""
    robots.set("empty.test", "User-agent: *\nAllow: /\n")
    route = mock_http.get(url__startswith="https://empty.test/").respond(200, html="<html></html>")

    assert await BoardDiscovery(client, max_pages_per_domain=3).for_domain("empty.test") == []
    assert route.call_count <= 3


async def test_discovery_respects_robots(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    robots.set("private.test", "User-agent: *\nDisallow: /\n")
    mock_http.get(url__startswith="https://private.test/").respond(
        200, html='<a href="https://jobs.lever.co/private">roles</a>'
    )
    assert await BoardDiscovery(client).for_domain("private.test") == []


def test_every_discovered_provider_has_an_adapter() -> None:
    """Recognising a board we cannot then crawl would be a dead end."""
    from hiringmap.ingest.discovery import BOARD_PATTERNS

    assert set(BOARD_PATTERNS) <= set(ADAPTERS)


def test_merge_preserves_existing_tokens() -> None:
    merged = merge_into_boards(
        {"lever": ["existing"]},
        [BoardMatch("lever", "new", "x"), BoardMatch("lever", "existing", "x")],
    )
    assert merged["lever"] == ["existing", "new"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("https://www.acme.com/careers", "acme.com"),
        ("acme.com", "acme.com"),
        ("https://jobs.acme.co.in", "jobs.acme.co.in"),
    ],
)
def test_domain_of(value: str, expected: str) -> None:
    assert domain_of(value) == expected
