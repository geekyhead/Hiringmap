"""JSearch, the Tier 3 aggregator.

The fixture is a real SSE response with descriptions trimmed, so the transport
framing under test is the framing the API actually sends.
"""

from __future__ import annotations

import datetime as dt
import pathlib
from decimal import Decimal

import pytest
import respx
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.config import Settings
from hiringmap.enums import EmploymentType, GeocodeConfidence, JobSource, WorkMode
from hiringmap.ingest.adapters.jsearch import JSearchAdapter, _unwrap_mcp
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.types import RawJob

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
ENDPOINT = "https://prod.api.market/api/mcp/openwebninja/jobsearch"


def sse_body() -> str:
    return (FIXTURES / "jsearch_sse.txt").read_text(encoding="utf-8")


@pytest.fixture
def jsearch_settings(crawl_settings: Settings) -> Settings:
    return crawl_settings.model_copy(
        update={
            "jsearch_api_key": "test-key",
            "jsearch_endpoint": ENDPOINT,
            "jsearch_excluded_publishers": "LinkedIn,Indeed,Naukri",
        }
    )


@pytest.fixture
async def jsearch_client(jsearch_settings: Settings, mock_http: respx.MockRouter) -> CrawlClient:
    client = CrawlClient(jsearch_settings)
    return client


async def _collect(adapter: JSearchAdapter) -> list[RawJob]:
    return [job async for job in adapter.discover()]


async def test_maps_a_posting_with_coordinates(
    jsearch_client: CrawlClient, jsearch_settings: Settings, mock_http: respx.MockRouter
) -> None:
    """Coordinates are the reason this source is worth the money: no ATS board
    gives them, so these pins are exact rather than a jittered centroid."""
    mock_http.post(ENDPOINT).respond(200, text=sse_body())

    jobs = await _collect(
        JSearchAdapter(jsearch_client, "engineer in Bengaluru", settings=jsearch_settings)
    )
    first = jobs[0]

    assert first.source is JobSource.JSEARCH
    assert first.company.name == "Cisco"
    location = first.locations[0]
    assert location.has_coordinates
    assert location.city == "Bengaluru"
    assert location.country == "IN"


async def test_source_coordinates_place_the_job_without_a_geocoder_call(
    jsearch_client: CrawlClient,
    jsearch_settings: Settings,
    mock_http: respx.MockRouter,
    session: AsyncSession,
) -> None:
    """The coordinates still earn their keep -- they put the posting in the
    right city with no provider round trip -- but they are the city centroid,
    so the pin is city-confidence rather than exact."""
    from hiringmap.ingest.geocode.geocoder import Geocoder

    mock_http.post(ENDPOINT).respond(200, text=sse_body())
    jobs = await _collect(JSearchAdapter(jsearch_client, "q", settings=jsearch_settings))

    result = await Geocoder(session, providers=[]).geocode(jobs[0].locations[0])
    assert result is not None
    assert result.confidence is GeocodeConfidence.CITY
    assert result.city == "Bengaluru"


async def test_prefers_a_direct_apply_link(
    jsearch_client: CrawlClient, jsearch_settings: Settings, mock_http: respx.MockRouter
) -> None:
    """apply_options lists every publisher carrying the job. The employer's own
    link beats a board redirect for the candidate and rots less often."""
    mock_http.post(ENDPOINT).respond(200, text=sse_body())

    jobs = await _collect(JSearchAdapter(jsearch_client, "q", settings=jsearch_settings))
    designer = next(job for job in jobs if job.title == "Staff Product Designer")
    assert designer.apply_url == "https://peregrine.example/careers/designer"


async def test_maps_remote_and_salary(
    jsearch_client: CrawlClient, jsearch_settings: Settings, mock_http: respx.MockRouter
) -> None:
    mock_http.post(ENDPOINT).respond(200, text=sse_body())

    jobs = await _collect(JSearchAdapter(jsearch_client, "q", settings=jsearch_settings))
    designer = next(job for job in jobs if job.title == "Staff Product Designer")
    assert designer.work_mode is WorkMode.REMOTE
    assert designer.salary is not None
    assert designer.salary.min_amount == Decimal("2500000")


async def test_parses_the_en_dash_employment_type(
    jsearch_client: CrawlClient, jsearch_settings: Settings, mock_http: respx.MockRouter
) -> None:
    """The API writes "Full–time" with an en dash, which a naive map misses."""
    mock_http.post(ENDPOINT).respond(200, text=sse_body())
    jobs = await _collect(JSearchAdapter(jsearch_client, "q", settings=jsearch_settings))
    assert jobs[0].employment_type is EmploymentType.FULL_TIME


async def test_posted_at_is_parsed(
    jsearch_client: CrawlClient, jsearch_settings: Settings, mock_http: respx.MockRouter
) -> None:
    mock_http.post(ENDPOINT).respond(200, text=sse_body())
    jobs = await _collect(JSearchAdapter(jsearch_client, "q", settings=jsearch_settings))
    assert jobs[0].posted_at is not None
    assert jobs[0].posted_at.tzinfo is dt.UTC


async def test_excluded_publishers_are_sent_upstream(
    jsearch_client: CrawlClient, jsearch_settings: Settings, mock_http: respx.MockRouter
) -> None:
    """The no-Naukri/Indeed rule is enforced at the request, not after the
    fact, so their listings never reach our database at all."""
    route = mock_http.post(ENDPOINT).respond(200, text=sse_body())
    await _collect(JSearchAdapter(jsearch_client, "q", settings=jsearch_settings))

    import json

    sent = json.loads(route.calls.last.request.content)
    arguments = sent["params"]["arguments"]["query"]
    assert arguments["exclude_job_publishers"] == "LinkedIn,Indeed,Naukri"
    assert arguments["country"] == "in"
    # 20 pages for 3 credits beats 20 single-page calls for 20.
    assert arguments["num_pages"] == 20


async def test_the_api_key_is_sent_as_a_bearer_token(
    jsearch_client: CrawlClient, jsearch_settings: Settings, mock_http: respx.MockRouter
) -> None:
    route = mock_http.post(ENDPOINT).respond(200, text=sse_body())
    await _collect(JSearchAdapter(jsearch_client, "q", settings=jsearch_settings))
    assert route.calls.last.request.headers["Authorization"] == "Bearer test-key"


async def test_a_missing_key_fails_loudly(
    crawl_settings: Settings, mock_http: respx.MockRouter
) -> None:
    client = CrawlClient(crawl_settings)
    adapter = JSearchAdapter(client, "q", settings=crawl_settings)
    with pytest.raises(CrawlError, match="JSEARCH_API_KEY"):
        await _collect(adapter)
    await client.aclose()


# ------------------------------------------------------------------ framing


def test_unwraps_the_doubly_wrapped_payload() -> None:
    """SSE frame -> JSON-RPC envelope -> text block -> the actual JSON."""
    payload = _unwrap_mcp(sse_body(), "q")
    assert payload["status"] == "OK"
    assert len(payload["data"]) == 2


def test_an_upstream_error_is_surfaced() -> None:
    """ "No active Subscription found" arrives as a successful JSON-RPC result
    carrying an error string, so isError has to be checked explicitly."""
    body = (
        'event: message\ndata: {"result":{"content":[{"type":"text",'
        '"text":"Error 400: {\\"message\\":\\"No active Subscription found.\\"}"}],'
        '"isError":true},"jsonrpc":"2.0","id":1}\n\n'
    )
    with pytest.raises(CrawlError, match="No active Subscription"):
        _unwrap_mcp(body, "q")


@pytest.mark.parametrize(
    "body",
    [
        "",
        "event: message\n",
        "event: message\ndata: not-json\n",
        'event: message\ndata: {"error":{"code":-32000}}\n',
    ],
)
def test_malformed_frames_raise_rather_than_return_nothing(body: str) -> None:
    with pytest.raises(CrawlError):
        _unwrap_mcp(body, "q")


def test_licensed_api_origins_are_narrow() -> None:
    """The robots exemption must only ever cover an endpoint we hold a key for."""
    without = Settings(jsearch_api_key="", jsearch_endpoint=ENDPOINT)
    assert without.licensed_api_origins == frozenset()

    with_key = Settings(jsearch_api_key="k", jsearch_endpoint=ENDPOINT)
    assert with_key.licensed_api_origins == frozenset({"https://prod.api.market"})


def test_quota_exhaustion_is_its_own_error() -> None:
    """The plan running out arrives as a 429 inside a *successful* JSON-RPC
    result. It has to be distinguishable from a normal failure, because every
    remaining query would fail the same way."""
    from hiringmap.ingest.client import QuotaExhaustedError

    body = (
        'event: message\ndata: {"result":{"content":[{"type":"text",'
        '"text":"Error 429: {\\"message\\":\\"No more API calls left.\\"}"}],'
        '"isError":true},"jsonrpc":"2.0","id":1}\n\n'
    )
    with pytest.raises(QuotaExhaustedError):
        _unwrap_mcp(body, "q")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.foundit.in/job/123",
        "https://foundit.in/job/123",
        "https://www.naukri.com/job-listings-x",
        "https://www.indeed.com/viewjob?jk=1",
    ],
)
def test_banned_hosts_are_never_the_apply_destination(url: str) -> None:
    """exclude_job_publishers stops us taking *their* listing. It does not stop
    the same site appearing inside someone else's apply_options, and picking it
    there would break the promise just as thoroughly."""
    from hiringmap.ingest.adapters.jsearch import _best_apply_link

    banned = Settings().banned_apply_host_set
    entry = {
        "apply_options": [{"apply_link": url, "is_direct": True}],
        "job_apply_link": url,
    }
    assert _best_apply_link(entry, banned) == (None, False)


def test_a_clean_link_still_wins_over_a_banned_direct_one() -> None:
    from hiringmap.ingest.adapters.jsearch import _best_apply_link

    banned = Settings().banned_apply_host_set
    entry = {
        "apply_options": [
            {"apply_link": "https://www.foundit.in/job/1", "is_direct": True},
            {"apply_link": "https://careers.acme.com/1", "is_direct": False},
        ]
    }
    assert _best_apply_link(entry, banned) == ("https://careers.acme.com/1", False)


def test_linkedin_is_an_allowed_destination() -> None:
    """Deliberate, and narrower than it looks. The Tier 4 rule this reverses
    was about *scraping* LinkedIn -- we still never fetch it. This only lets a
    listing a licensed aggregator already carries link to its public posting,
    exactly as bebee and jobaaj links already do."""
    from hiringmap.ingest.adapters.jsearch import _best_apply_link

    banned = Settings().banned_apply_host_set
    entry = {"apply_options": [{"apply_link": "https://in.linkedin.com/jobs/view/9"}]}
    assert _best_apply_link(entry, banned) == ("https://in.linkedin.com/jobs/view/9", False)


def test_an_employer_link_still_beats_linkedin() -> None:
    """LinkedIn being allowed must not demote the employer's own form: a job
    behind a login wall is a worse destination than one that is not."""
    from hiringmap.ingest.adapters.jsearch import _best_apply_link

    banned = Settings().banned_apply_host_set
    entry = {
        "apply_options": [
            {"apply_link": "https://in.linkedin.com/jobs/view/9", "is_direct": False},
            {"apply_link": "https://careers.acme.com/1", "is_direct": True},
        ]
    }
    assert _best_apply_link(entry, banned) == ("https://careers.acme.com/1", True)


def test_a_lookalike_host_is_not_banned() -> None:
    from hiringmap.ingest.adapters.jsearch import _best_apply_link

    banned = Settings().banned_apply_host_set
    entry = {"apply_options": [{"apply_link": "https://notfoundit.in/job/1", "is_direct": True}]}
    assert _best_apply_link(entry, banned) == ("https://notfoundit.in/job/1", True)


async def test_aggregator_coordinates_do_not_stack_every_employer_on_one_point(
    jsearch_client: CrawlClient,
    jsearch_settings: Settings,
    mock_http: respx.MockRouter,
    session: AsyncSession,
) -> None:
    """JSearch returns the city centroid, not an address: 636 different
    Bengaluru employers came back on the identical coordinate. Trusting it as
    exact skipped the scatter and made the pin unopenable at any zoom."""
    from hiringmap.ingest.geocode.geocoder import Geocoder

    mock_http.post(ENDPOINT).respond(200, text=sse_body())
    jobs = await _collect(JSearchAdapter(jsearch_client, "q", settings=jsearch_settings))
    location = jobs[0].locations[0]
    assert location.has_coordinates
    assert location.coordinates_are_precise is False

    geocoder = Geocoder(session, providers=[])
    first = await geocoder.geocode(location, jitter_key="Acme")
    second = await geocoder.geocode(location, jitter_key="Globex")
    assert first is not None and second is not None
    assert first.confidence is GeocodeConfidence.CITY
    # Same city, same source coordinate, different employers -> different pins.
    assert (first.lat, first.lng) != (second.lat, second.lng)


async def test_the_same_company_lands_in_the_same_place_every_run(
    jsearch_client: CrawlClient,
    jsearch_settings: Settings,
    mock_http: respx.MockRouter,
    session: AsyncSession,
) -> None:
    from hiringmap.ingest.geocode.geocoder import Geocoder

    mock_http.post(ENDPOINT).respond(200, text=sse_body())
    jobs = await _collect(JSearchAdapter(jsearch_client, "q", settings=jsearch_settings))
    location = jobs[0].locations[0]

    a = await Geocoder(session, providers=[]).geocode(location, jitter_key="Acme")
    b = await Geocoder(session, providers=[]).geocode(location, jitter_key="Acme")
    assert a is not None and b is not None
    assert (a.lat, a.lng) == (b.lat, b.lng)


def test_the_shipped_publisher_exclusions_no_longer_cover_linkedin() -> None:
    """Pins the policy itself rather than the plumbing. The fixture above
    overrides this list, so without this a change to the default would pass
    every other test in the file.

    Read off the field rather than an instance: Settings loads .env, so an
    instance would assert on whatever the developer happens to have locally.
    """
    field = Settings.model_fields["jsearch_excluded_publishers"]
    default = str(field.default)
    assert "LinkedIn" not in default
    # The rest of the Tier 4 list is unchanged.
    for publisher in ("Indeed", "Naukri", "Glassdoor", "Foundit"):
        assert publisher in default
