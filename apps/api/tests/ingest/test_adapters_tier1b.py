"""Workable, Recruitee and Personio, against recorded response shapes.

These three were added after probing nine ATS vendors; the five that are not
here are unavailable for reasons recorded in ``registry.UNAVAILABLE``.
"""

from __future__ import annotations

import datetime as dt
import pathlib

import pytest
import respx

from hiringmap.enums import EmploymentType, JobSource, WorkMode
from hiringmap.ingest.adapters.personio import PersonioAdapter
from hiringmap.ingest.adapters.recruitee import RecruiteeAdapter
from hiringmap.ingest.adapters.workable import WorkableAdapter
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.geocode.gazetteer import get_gazetteer
from hiringmap.ingest.registry import ADAPTERS, UNAVAILABLE
from hiringmap.ingest.types import RawJob
from tests.ingest.conftest import load_fixture

FIXTURES = pathlib.Path(__file__).parent / "fixtures"


async def _collect(adapter: object) -> list[RawJob]:
    return [job async for job in adapter.discover()]  # type: ignore[attr-defined]


def _cities(job: RawJob) -> list[str]:
    gazetteer = get_gazetteer()
    cities: list[str] = []
    for location in job.locations:
        hit = gazetteer.resolve(city=location.city, locality=location.locality, raw=location.raw)
        if hit is not None and hit.city not in cities:
            cities.append(hit.city)
    return cities


# ------------------------------------------------------------------ workable


@pytest.fixture
def workable(mock_http: respx.MockRouter) -> None:
    mock_http.get("https://apply.workable.com/api/v1/widget/accounts/peregrine").respond(
        200, json=load_fixture("workable_account.json")
    )


async def test_workable_maps_core_fields(client: CrawlClient, workable: None) -> None:
    jobs = await _collect(WorkableAdapter(client, "peregrine"))
    first = jobs[0]
    assert first.source is JobSource.WORKABLE
    assert first.company.name == "Peregrine Payments"
    assert first.title == "Analytics Engineer"
    assert first.source_job_id == "B76C11B977"
    assert first.apply_url.endswith("/apply")
    assert first.employment_type is EmploymentType.FULL_TIME
    assert first.posted_at == dt.datetime(2026, 7, 10, tzinfo=dt.UTC)
    assert first.department == "Business Intelligence"


async def test_workable_keeps_every_visible_location(client: CrawlClient, workable: None) -> None:
    jobs = await _collect(WorkableAdapter(client, "peregrine"))
    assert _cities(jobs[0]) == ["Bengaluru", "Pune"]


async def test_workable_skips_hidden_locations(client: CrawlClient, workable: None) -> None:
    """A hidden location is one the company chose not to publish."""
    jobs = await _collect(WorkableAdapter(client, "peregrine"))
    assert all("London" not in location.raw for location in jobs[0].locations)


async def test_workable_carries_the_country_code(client: CrawlClient, workable: None) -> None:
    """The India filter keys off this, so it must survive the mapping."""
    jobs = await _collect(WorkableAdapter(client, "peregrine"))
    assert {location.country for location in jobs[0].locations} == {"IN"}


async def test_workable_flags_telecommuting_as_remote(client: CrawlClient, workable: None) -> None:
    jobs = await _collect(WorkableAdapter(client, "peregrine"))
    designer = next(job for job in jobs if job.title == "Staff Product Designer")
    assert designer.work_mode is WorkMode.REMOTE


async def test_workable_rejects_a_malformed_account(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    mock_http.get("https://apply.workable.com/api/v1/widget/accounts/broken").respond(
        200, json={"name": "Broken"}
    )
    with pytest.raises(CrawlError, match="no jobs array"):
        await _collect(WorkableAdapter(client, "broken"))


# ----------------------------------------------------------------- recruitee


@pytest.fixture
def recruitee(mock_http: respx.MockRouter) -> None:
    mock_http.get("https://tessellate.recruitee.com/api/offers/").respond(
        200, json=load_fixture("recruitee_offers.json")
    )


async def test_recruitee_maps_core_fields(client: CrawlClient, recruitee: None) -> None:
    jobs = await _collect(RecruiteeAdapter(client, "tessellate"))
    assert len(jobs) == 1
    job = jobs[0]
    assert job.source is JobSource.RECRUITEE
    assert job.company.name == "Tessellate Analytics"
    assert job.title == "Senior Backend Engineer"
    assert job.source_job_id == "2201"
    assert job.employment_type is EmploymentType.FULL_TIME
    assert job.work_mode is WorkMode.HYBRID
    assert job.posted_at == dt.datetime(2026, 8, 5, 10, 10, 39, tzinfo=dt.UTC)


async def test_recruitee_skips_closed_offers(client: CrawlClient, recruitee: None) -> None:
    jobs = await _collect(RecruiteeAdapter(client, "tessellate"))
    assert all(job.title != "Closed Role" for job in jobs)


async def test_recruitee_street_address_reaches_a_locality(
    client: CrawlClient, recruitee: None
) -> None:
    """Recruitee publishes a street, which is what beats a city centroid."""
    jobs = await _collect(RecruiteeAdapter(client, "tessellate"))
    location = jobs[0].locations[0]
    assert location.pincode == "500081"
    hit = get_gazetteer().resolve(city=location.city, locality=location.locality, raw=location.raw)
    assert hit is not None
    assert (hit.city, hit.locality) == ("Hyderabad", "HITEC City")


async def test_recruitee_joins_description_and_requirements(
    client: CrawlClient, recruitee: None
) -> None:
    jobs = await _collect(RecruiteeAdapter(client, "tessellate"))
    assert jobs[0].description_text is not None
    assert "ingestion services" in jobs[0].description_text
    assert "5+ years" in jobs[0].description_text


# ------------------------------------------------------------------ personio


@pytest.fixture
def personio(mock_http: respx.MockRouter) -> None:
    mock_http.get("https://northwind.jobs.personio.de/xml").respond(
        200, text=(FIXTURES / "personio_feed.xml").read_text(encoding="utf-8")
    )


async def test_personio_maps_core_fields(client: CrawlClient, personio: None) -> None:
    jobs = await _collect(PersonioAdapter(client, "northwind"))
    first = jobs[0]
    assert first.source is JobSource.PERSONIO
    assert first.title == "Staff Software Engineer, Data Platform"
    assert first.source_job_id == "1834171"
    assert first.apply_url.endswith("/job/1834171")
    assert first.employment_type is EmploymentType.FULL_TIME


async def test_personio_uses_the_subcompany_as_the_employer(
    client: CrawlClient, personio: None
) -> None:
    """One feed can serve a whole group; the subcompany is the real employer."""
    jobs = await _collect(PersonioAdapter(client, "northwind"))
    assert jobs[0].company.name == "Northwind Logistics Cloud"


async def test_personio_collects_additional_offices(client: CrawlClient, personio: None) -> None:
    jobs = await _collect(PersonioAdapter(client, "northwind"))
    assert _cities(jobs[0]) == ["Bengaluru", "Pune"]


@pytest.mark.parametrize(
    ("index", "expected"),
    [(0, (7, 10)), (1, (0, 1))],
)
async def test_personio_publishes_a_real_experience_band(
    client: CrawlClient, personio: None, index: int, expected: tuple[int, int]
) -> None:
    """The only Tier 1 source that states this outright rather than burying it
    in prose, so it must not be dropped on the floor."""
    jobs = await _collect(PersonioAdapter(client, "northwind"))
    job = jobs[index]
    assert (job.experience_min_years, job.experience_max_years) == expected


async def test_personio_rejects_invalid_xml(
    client: CrawlClient, mock_http: respx.MockRouter
) -> None:
    mock_http.get("https://broken.jobs.personio.de/xml").respond(200, text="<not xml")
    with pytest.raises(CrawlError, match="not valid XML"):
        await _collect(PersonioAdapter(client, "broken"))


# ------------------------------------------------------------------ registry


def test_every_viable_provider_is_registered() -> None:
    assert set(ADAPTERS) == {
        "greenhouse",
        "lever",
        "ashby",
        "workable",
        "recruitee",
        "personio",
        "workday",
        "jsearch",
        "jsonld_careers",
    }


def test_unavailable_providers_record_why() -> None:
    """Each of these was probed. The reason is a measured result, so it belongs
    in the code rather than in someone's memory."""
    for name in ("smartrecruiters", "keka", "darwinbox", "zoho_recruit", "teamtailor"):
        assert name in UNAVAILABLE
        assert len(UNAVAILABLE[name]) > 20
