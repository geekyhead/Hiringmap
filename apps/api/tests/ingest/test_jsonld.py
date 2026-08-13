"""Tier 2: schema.org JobPosting extraction, sitemap discovery, and the adapter.

All against recorded markup. No live network.
"""

from __future__ import annotations

import datetime as dt
import pathlib
from decimal import Decimal

import pytest
import respx

from hiringmap.enums import EmploymentType, JobSource, SalaryPeriod, WorkMode
from hiringmap.ingest.adapters.jsonld_careers import JsonLdCareersAdapter
from hiringmap.ingest.client import CrawlClient
from hiringmap.ingest.geocode.gazetteer import get_gazetteer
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
from hiringmap.ingest.sitemap import looks_like_a_job_url
from hiringmap.ingest.types import RawJob
from tests.ingest.conftest import RobotsControl

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def fixture_html(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


SITEMAP_INDEX = """<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <sitemap><loc>https://peregrine.test/sitemap-blog.xml</loc></sitemap>
  <sitemap><loc>https://peregrine.test/sitemap-jobs.xml</loc></sitemap>
</sitemapindex>
"""

JOBS_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://peregrine.test/careers/senior-platform-engineer</loc></url>
  <url><loc>https://peregrine.test/careers/data-analyst</loc></url>
  <url><loc>https://peregrine.test/about</loc></url>
  <url><loc>https://peregrine.test/careers</loc></url>
</urlset>
"""

BLOG_SITEMAP = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://peregrine.test/blog/hello-world</loc></url>
</urlset>
"""


# ------------------------------------------------------------------ extraction


def test_finds_a_posting_and_ignores_other_markup() -> None:
    postings = find_job_postings(iter_json_ld(fixture_html("jsonld_job_page.html")))
    assert len(postings) == 1
    assert postings[0]["title"] == "Senior Platform Engineer"


def test_finds_postings_nested_in_a_graph() -> None:
    postings = find_job_postings(iter_json_ld(fixture_html("jsonld_graph_page.html")))
    assert [p["title"] for p in postings] == ["Staff Product Designer", "Data Analyst"]


def test_one_broken_block_does_not_lose_the_page() -> None:
    """Sites routinely ship a valid JobPosting next to a broken BreadcrumbList."""
    assert find_job_postings(iter_json_ld(fixture_html("jsonld_graph_page.html")))


def test_a_page_with_no_markup_yields_nothing() -> None:
    assert find_job_postings(iter_json_ld("<html><body>No jobs here</body></html>")) == []


def test_type_may_be_a_list() -> None:
    postings = find_job_postings(iter_json_ld(fixture_html("jsonld_graph_page.html")))
    assert postings[0]["@type"] == ["JobPosting"]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-08-04", dt.datetime(2026, 8, 4, tzinfo=dt.UTC)),
        ("2026-08-04T10:30:00Z", dt.datetime(2026, 8, 4, 10, 30, tzinfo=dt.UTC)),
        ("not a date", None),
        (None, None),
    ],
)
def test_date_parsing(raw: str | None, expected: dt.datetime | None) -> None:
    parsed = parse_datetime(raw)
    if expected is None:
        assert parsed is None
    else:
        assert parsed == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("FULL_TIME", EmploymentType.FULL_TIME),
        (["PART_TIME"], EmploymentType.PART_TIME),
        ("CONTRACTOR", EmploymentType.CONTRACT),
        ("INTERN", EmploymentType.INTERNSHIP),
        ("nonsense", None),
    ],
)
def test_employment_type_parsing(raw: object, expected: EmploymentType | None) -> None:
    assert parse_employment_type(raw) is expected


def test_salary_parsing() -> None:
    posting = find_job_postings(iter_json_ld(fixture_html("jsonld_job_page.html")))[0]
    salary = parse_salary(posting["baseSalary"])
    assert salary is not None
    assert salary.min_amount == Decimal("4000000")
    assert salary.max_amount == Decimal("6500000")
    assert salary.currency == "INR"
    assert salary.period is SalaryPeriod.YEAR


def test_a_zero_salary_is_treated_as_absent() -> None:
    """Placeholder zeroes are common and would render as "₹0" in the drawer."""
    assert parse_salary({"currency": "INR", "value": {"minValue": 0, "maxValue": 0}}) is None


def test_identifier_parsing() -> None:
    posting = find_job_postings(iter_json_ld(fixture_html("jsonld_job_page.html")))[0]
    assert parse_identifier(posting) == "PP-2291"


def test_organization_parsing() -> None:
    posting = find_job_postings(iter_json_ld(fixture_html("jsonld_job_page.html")))[0]
    name, website, logo = parse_organization(posting)
    assert name == "Peregrine Payments"
    assert website == "https://peregrine.test"
    assert logo == "https://peregrine.test/logo.png"


def test_postal_address_gives_a_street_level_location() -> None:
    """The reason this source beats an ATS board: it resolves to a locality
    rather than a city centroid."""
    posting = find_job_postings(iter_json_ld(fixture_html("jsonld_job_page.html")))[0]
    locations, is_remote = parse_locations(posting)
    assert not is_remote
    assert len(locations) == 1
    assert locations[0].city == "Bengaluru"
    assert locations[0].pincode == "560066"
    assert locations[0].country == "IN"

    hit = get_gazetteer().resolve(
        city=locations[0].city, locality=locations[0].locality, raw=locations[0].raw
    )
    assert hit is not None
    assert hit.locality == "Whitefield", "a street address should beat the city centroid"


def test_telecommute_is_recognised_as_remote() -> None:
    postings = find_job_postings(iter_json_ld(fixture_html("jsonld_graph_page.html")))
    _, is_remote = parse_locations(postings[0])
    assert is_remote


def test_multiple_job_locations_are_all_kept() -> None:
    postings = find_job_postings(iter_json_ld(fixture_html("jsonld_graph_page.html")))
    locations, _ = parse_locations(postings[1])
    assert [location.city for location in locations] == ["Pune", "Hyderabad"]


# -------------------------------------------------------------------- sitemap


@pytest.mark.parametrize(
    "url",
    [
        "https://x.test/careers/senior-engineer",
        "https://x.test/jobs/12345",
        "https://x.test/job/backend-dev",
        "https://x.test/openings/data-analyst",
    ],
)
def test_job_urls_are_recognised(url: str) -> None:
    assert looks_like_a_job_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://x.test/blog/hello",
        "https://x.test/about",
        "https://x.test/careers",
        "https://x.test/jobs/",
        "https://x.test/pricing",
    ],
)
def test_non_job_urls_are_rejected(url: str) -> None:
    """Listing pages and marketing pages are not postings."""
    assert not looks_like_a_job_url(url)


# -------------------------------------------------------------------- adapter


@pytest.fixture
def careers_site(mock_http: respx.MockRouter, robots: RobotsControl) -> respx.MockRouter:
    robots.set(
        "peregrine.test",
        "User-agent: *\nAllow: /\nSitemap: https://peregrine.test/sitemap.xml\n",
    )
    mock_http.get("https://peregrine.test/sitemap.xml").respond(200, text=SITEMAP_INDEX)
    mock_http.get("https://peregrine.test/sitemap-jobs.xml").respond(200, text=JOBS_SITEMAP)
    mock_http.get("https://peregrine.test/sitemap-blog.xml").respond(200, text=BLOG_SITEMAP)
    mock_http.get("https://peregrine.test/careers/senior-platform-engineer").respond(
        200, text=fixture_html("jsonld_job_page.html")
    )
    mock_http.get("https://peregrine.test/careers/data-analyst").respond(
        200, text=fixture_html("jsonld_graph_page.html")
    )
    mock_http.get(url__startswith="https://peregrine.test/").respond(200, text="<html></html>")
    return mock_http


async def _collect(adapter: JsonLdCareersAdapter) -> list[RawJob]:
    return [job async for job in adapter.discover()]


async def test_adapter_finds_jobs_via_the_sitemap(
    client: CrawlClient, careers_site: respx.MockRouter
) -> None:
    jobs = await _collect(JsonLdCareersAdapter(client, "peregrine.test"))
    titles = {job.title for job in jobs}
    assert "Senior Platform Engineer" in titles
    assert "Data Analyst" in titles


async def test_adapter_normalises_its_target(client: CrawlClient) -> None:
    for raw in ("https://www.peregrine.test/", "www.peregrine.test", "PEREGRINE.TEST"):
        assert JsonLdCareersAdapter(client, raw).target == "peregrine.test"


async def test_adapter_maps_the_full_posting(
    client: CrawlClient, careers_site: respx.MockRouter
) -> None:
    jobs = await _collect(JsonLdCareersAdapter(client, "peregrine.test"))
    job = next(j for j in jobs if j.title == "Senior Platform Engineer")

    assert job.source is JobSource.JSONLD_CAREERS
    assert job.company.name == "Peregrine Payments"
    assert job.source_job_id == "PP-2291"
    assert job.apply_url == "https://peregrine.test/careers/senior-platform-engineer"
    assert job.employment_type is EmploymentType.FULL_TIME
    assert job.salary is not None and job.salary.currency == "INR"
    assert job.posted_at == dt.datetime(2026, 8, 4, tzinfo=dt.UTC)


async def test_adapter_marks_a_telecommute_posting_remote(
    client: CrawlClient, careers_site: respx.MockRouter
) -> None:
    jobs = await _collect(JsonLdCareersAdapter(client, "peregrine.test"))
    designer = next(j for j in jobs if j.title == "Staff Product Designer")
    assert designer.work_mode is WorkMode.REMOTE


async def test_adapter_gives_up_on_a_site_with_no_markup(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    """A careers site with no JSON-LD must cost a handful of requests, not forty."""
    robots.set("barren.test", "User-agent: *\nAllow: /\n")
    mock_http.get(url__startswith="https://barren.test/").respond(200, text="<html></html>")

    adapter = JsonLdCareersAdapter(client, "barren.test")
    assert await _collect(adapter) == []
    assert adapter.pages_fetched <= 10


async def test_adapter_respects_robots(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    """A site that disallows its careers section is simply not crawled."""
    robots.set("private.test", "User-agent: *\nDisallow: /careers\nDisallow: /jobs\n")
    mock_http.get(url__startswith="https://private.test/").respond(200, text="<html></html>")

    adapter = JsonLdCareersAdapter(client, "private.test")
    assert await _collect(adapter) == []


async def test_adapter_outranks_an_ats_board() -> None:
    """A company's own careers page is the better apply URL, so it must win
    the dedup upgrade against Greenhouse."""
    from hiringmap.enums import SOURCE_PRIORITY

    assert SOURCE_PRIORITY[JobSource.JSONLD_CAREERS] < SOURCE_PRIORITY[JobSource.GREENHOUSE]


async def test_adapter_abandons_a_domain_that_keeps_failing(
    client: CrawlClient, mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    """A site that times out once times out on every page, and each timeout
    costs the whole retry budget. One unreachable domain was spending four
    minutes before this stopped it.
    """
    import httpx

    robots.set("timeouts.test", "User-agent: *\nAllow: /\n")
    route = mock_http.get(url__startswith="https://timeouts.test/").mock(
        side_effect=httpx.ReadTimeout("too slow")
    )

    adapter = JsonLdCareersAdapter(client, "timeouts.test")
    assert await _collect(adapter) == []
    assert adapter.fetch_failures == 3, "must stop at the failure budget"
    # Bounded overall: four sitemap probes and three careers pages, each with
    # its retries, rather than the full 40-page budget.
    assert route.call_count <= 30
