"""Adapter tests, all against recorded response shapes. No live network."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
import respx

from hiringmap.enums import EmploymentType, JobSource, WorkMode
from hiringmap.ingest.adapters.ashby import AshbyAdapter
from hiringmap.ingest.adapters.greenhouse import GreenhouseAdapter
from hiringmap.ingest.adapters.lever import LeverAdapter
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.geocode.gazetteer import get_gazetteer
from hiringmap.ingest.types import RawJob
from tests.ingest.conftest import load_fixture


async def _collect(adapter: object) -> list[RawJob]:
    return [job async for job in adapter.discover()]  # type: ignore[attr-defined]


def _resolved_cities(job: RawJob) -> list[str]:
    """Cities as the gazetteer resolves them, in the order the board listed."""
    gazetteer = get_gazetteer()
    cities: list[str] = []
    for location in job.locations:
        hit = gazetteer.resolve(city=location.city, locality=location.locality, raw=location.raw)
        if hit is not None and hit.city not in cities:
            cities.append(hit.city)
    return cities


# ---------------------------------------------------------------- greenhouse


@pytest.fixture
def greenhouse(mock_http: respx.MockRouter) -> None:
    mock_http.get("https://boards-api.greenhouse.io/v1/boards/peregrine").respond(
        200, json=load_fixture("greenhouse_board.json")
    )
    mock_http.get("https://boards-api.greenhouse.io/v1/boards/peregrine/jobs").respond(
        200, json=load_fixture("greenhouse_jobs.json")
    )


async def test_greenhouse_reads_the_company_name_from_the_board(
    client: CrawlClient, greenhouse: None
) -> None:
    jobs = await _collect(GreenhouseAdapter(client, "peregrine"))
    assert all(job.company.name == "Peregrine Payments" for job in jobs)


async def test_greenhouse_maps_core_fields(client: CrawlClient, greenhouse: None) -> None:
    jobs = await _collect(GreenhouseAdapter(client, "peregrine"))
    first = jobs[0]
    assert first.title == "Senior Backend Engineer"
    assert first.source is JobSource.GREENHOUSE
    assert first.source_job_id == "4012345"
    assert first.apply_url == "https://boards.greenhouse.io/peregrine/jobs/4012345"
    assert first.department == "Engineering"


async def test_greenhouse_prefers_first_published_over_updated_at(
    client: CrawlClient, greenhouse: None
) -> None:
    """A job edited yesterday was not posted yesterday."""
    jobs = await _collect(GreenhouseAdapter(client, "peregrine"))
    assert jobs[0].posted_at == dt.datetime(2026, 7, 28, 13, 12, tzinfo=dt.UTC)


async def test_greenhouse_unescapes_double_encoded_content(
    client: CrawlClient, greenhouse: None
) -> None:
    """Greenhouse HTML-escapes its already-HTML content field."""
    jobs = await _collect(GreenhouseAdapter(client, "peregrine"))
    assert jobs[0].description_text is not None
    assert "<p>" not in jobs[0].description_text
    assert "5-8 years" in jobs[0].description_text


async def test_greenhouse_keeps_every_office(client: CrawlClient, greenhouse: None) -> None:
    """Assert on resolved cities, not parsed fields: Greenhouse writes
    "Mumbai, BKC" (city first) while other boards write locality first, so the
    parser's positional guess is not the contract. The gazetteer is."""
    jobs = await _collect(GreenhouseAdapter(client, "peregrine"))
    data_scientist = next(job for job in jobs if job.title == "Data Scientist, Risk")
    assert _resolved_cities(data_scientist) == ["Mumbai", "Bengaluru"]


async def test_greenhouse_marks_remote_postings(client: CrawlClient, greenhouse: None) -> None:
    jobs = await _collect(GreenhouseAdapter(client, "peregrine"))
    designer = next(job for job in jobs if job.title == "Staff Product Designer")
    assert designer.is_remote


async def test_greenhouse_survives_missing_board_metadata(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    """A 404 on the name lookup must not lose the jobs."""
    mock_http.get("https://boards-api.greenhouse.io/v1/boards/peregrine").respond(404)
    mock_http.get("https://boards-api.greenhouse.io/v1/boards/peregrine/jobs").respond(
        200, json=load_fixture("greenhouse_jobs.json")
    )
    jobs = await _collect(GreenhouseAdapter(client, "peregrine"))
    assert len(jobs) == 4
    assert jobs[0].company.name == "peregrine"


async def test_greenhouse_rejects_a_malformed_board(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    mock_http.get("https://boards-api.greenhouse.io/v1/boards/broken").respond(200, json={})
    mock_http.get("https://boards-api.greenhouse.io/v1/boards/broken/jobs").respond(
        200, json={"unexpected": True}
    )
    with pytest.raises(CrawlError, match="no jobs array"):
        await _collect(GreenhouseAdapter(client, "broken"))


# --------------------------------------------------------------------- lever


@pytest.fixture
def lever(mock_http: respx.MockRouter) -> None:
    mock_http.get("https://api.lever.co/v0/postings/tessellate").respond(
        200, json=load_fixture("lever_postings.json")
    )


async def test_lever_maps_core_fields(client: CrawlClient, lever: None) -> None:
    jobs = await _collect(LeverAdapter(client, "tessellate"))
    first = jobs[0]
    assert first.title == "Machine Learning Engineer"
    assert first.source is JobSource.LEVER
    assert first.apply_url.endswith("/apply")
    assert first.source_url.endswith("000000000001")
    assert first.employment_type is EmploymentType.FULL_TIME


async def test_lever_reads_workplace_type(client: CrawlClient, lever: None) -> None:
    """Lever's workplaceType is the cleanest remote signal any Tier 1 source gives."""
    jobs = await _collect(LeverAdapter(client, "tessellate"))
    by_title = {job.title: job for job in jobs}
    assert by_title["Machine Learning Engineer"].work_mode is WorkMode.HYBRID
    assert by_title["Engineering Manager, Platform"].work_mode is WorkMode.ONSITE
    assert by_title["Technical Writer"].work_mode is WorkMode.REMOTE


async def test_lever_collects_all_locations(client: CrawlClient, lever: None) -> None:
    jobs = await _collect(LeverAdapter(client, "tessellate"))
    assert _resolved_cities(jobs[0]) == ["Hyderabad", "Bengaluru"]


async def test_lever_converts_epoch_millis(client: CrawlClient, lever: None) -> None:
    jobs = await _collect(LeverAdapter(client, "tessellate"))
    posted = jobs[0].posted_at
    assert posted is not None
    assert posted.tzinfo is dt.UTC
    assert posted.year == 2026


async def test_lever_rejects_a_non_array_response(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    mock_http.get("https://api.lever.co/v0/postings/broken").respond(200, json={"error": "nope"})
    with pytest.raises(CrawlError, match="did not return an array"):
        await _collect(LeverAdapter(client, "broken"))


# --------------------------------------------------------------------- ashby


@pytest.fixture
def ashby(mock_http: respx.MockRouter) -> None:
    mock_http.get("https://api.ashbyhq.com/posting-api/job-board/northwind").respond(
        200, json=load_fixture("ashby_board.json")
    )


async def test_ashby_skips_unlisted_postings(client: CrawlClient, ashby: None) -> None:
    """isListed=false means a draft. Drafts are not open roles."""
    jobs = await _collect(AshbyAdapter(client, "northwind"))
    assert all("Draft" not in job.title for job in jobs)
    assert len(jobs) == 2


async def test_ashby_parses_compensation(client: CrawlClient, ashby: None) -> None:
    jobs = await _collect(AshbyAdapter(client, "northwind"))
    salary = jobs[0].salary
    assert salary is not None
    assert salary.min_amount == Decimal("4500000")
    assert salary.max_amount == Decimal("7000000")
    assert salary.currency == "INR"


async def test_ashby_keeps_secondary_locations(client: CrawlClient, ashby: None) -> None:
    jobs = await _collect(AshbyAdapter(client, "northwind"))
    cities = _resolved_cities(jobs[0])
    assert "Bengaluru" in cities
    assert "Gurugram" in cities


async def test_ashby_flags_remote_roles(client: CrawlClient, ashby: None) -> None:
    jobs = await _collect(AshbyAdapter(client, "northwind"))
    csm = next(job for job in jobs if job.title == "Customer Success Manager")
    assert csm.work_mode is WorkMode.REMOTE


async def test_adapters_never_call_the_network_directly() -> None:
    """Adapters take a CrawlClient and have no other way out.

    A guardrail, not a formality: the moment one imports httpx it can skip
    robots and the rate limiter, and nothing else would notice.
    """
    import pathlib

    adapters_dir = pathlib.Path(__file__).resolve().parents[2] / "src/hiringmap/ingest/adapters"
    offenders = [
        path.name
        for path in adapters_dir.glob("*.py")
        if "import httpx" in path.read_text(encoding="utf-8")
        or "import requests" in path.read_text(encoding="utf-8")
        or "urllib.request" in path.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"adapters must go through CrawlClient: {offenders}"
