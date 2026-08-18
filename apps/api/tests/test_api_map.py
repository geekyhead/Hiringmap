"""The public API: pins, drawer, apply redirect, filters, search.

Every test seeds its own companies through the pipeline's own upsert path, so
what is asserted is what the map would actually render.
"""

from __future__ import annotations

import datetime as dt

import pytest
import sqlalchemy as sa
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.api.filters import JobFilters
from hiringmap.enums import Domain, GeocodeConfidence, JobSource, JobStatus, WorkMode
from hiringmap.fingerprint import job_fingerprint, normalize_title, slugify
from hiringmap.models import ApplyClick, Company, CompanyLocation, Job

BENGALURU = (77.7500, 12.9698)
PUNE = (73.7389, 18.5913)
#: A viewport around Bengaluru, and one around all of India.
BLR_BBOX = "77.4,12.7,77.9,13.2"
INDIA_BBOX = "68,6,98,37"


async def seed_company(
    session: AsyncSession,
    name: str,
    *,
    city: str = "Bengaluru",
    state: str = "Karnataka",
    point: tuple[float, float] = BENGALURU,
    titles: list[tuple[str, Domain]] | None = None,
    work_mode: WorkMode = WorkMode.ONSITE,
    posted_days_ago: int = 3,
    salary: bool = False,
    confidence: GeocodeConfidence = GeocodeConfidence.LOCALITY,
) -> Company:
    company = Company(name=name, slug=slugify(name), industry="Software")
    session.add(company)
    await session.flush()

    location = CompanyLocation(
        company_id=company.id,
        label=f"{city}, Office",
        city=city,
        city_normalized=city,
        state=state,
        geom=f"SRID=4326;POINT({point[0]} {point[1]})",
        geocode_confidence=confidence,
    )
    session.add(location)
    await session.flush()

    posted = dt.datetime.now(dt.UTC) - dt.timedelta(days=posted_days_ago)
    for title, domain in titles or [("Backend Engineer", Domain.ENGINEERING)]:
        session.add(
            Job(
                company_id=company.id,
                location_id=location.id,
                title=title,
                title_normalized=normalize_title(title),
                domain=domain,
                work_mode=work_mode,
                apply_url=f"https://{company.slug}.example.invalid/jobs/{normalize_title(title)}",
                canonical_source=JobSource.GREENHOUSE,
                fingerprint=job_fingerprint(name, title, city),
                posted_at=posted,
                status=JobStatus.ACTIVE,
                salary_min=2_000_000 if salary else None,
                salary_max=3_000_000 if salary else None,
                salary_currency="INR" if salary else None,
            )
        )
    await session.flush()
    return company


# ------------------------------------------------------------------ zoom


async def test_low_zoom_returns_state_rollups(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(session, "Alpha Systems")
    await seed_company(session, "Beta Labs", city="Pune", state="Maharashtra", point=PUNE)

    response = await client.get(f"/api/v1/map/pins?bbox={INDIA_BBOX}&zoom=4")
    assert response.status_code == 200
    body = response.json()
    assert body["level"] == "state"
    assert {pin["name"] for pin in body["pins"]} == {"Karnataka", "Maharashtra"}
    assert all(pin["kind"] == "state" for pin in body["pins"])


async def test_mid_zoom_returns_city_rollups(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(session, "Alpha Systems")
    await seed_company(session, "Beta Labs", city="Pune", state="Maharashtra", point=PUNE)

    body = (await client.get(f"/api/v1/map/pins?bbox={INDIA_BBOX}&zoom=8")).json()
    assert body["level"] == "city"
    assert {pin["name"] for pin in body["pins"]} == {"Bengaluru", "Pune"}


async def test_high_zoom_returns_company_pins(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(
        session,
        "Alpha Systems",
        titles=[
            ("Backend Engineer", Domain.ENGINEERING),
            ("Data Scientist", Domain.DATA_AI),
            ("Account Executive", Domain.SALES),
        ],
    )

    body = (await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13")).json()
    assert body["level"] == "company"
    assert body["clustered"] is False
    pin = body["pins"][0]
    assert pin["kind"] == "company"
    assert pin["company_slug"] == "alpha-systems"
    assert pin["open_jobs"] == 3
    assert pin["geocode_confidence"] == "locality"


async def test_top_domains_are_the_biggest_three(
    client: AsyncClient, session: AsyncSession
) -> None:
    """Not an arbitrary three: the chip should say what they mostly hire for."""
    await seed_company(
        session,
        "Alpha Systems",
        titles=[
            *[(f"Backend Engineer {n}", Domain.ENGINEERING) for n in range(4)],
            *[(f"Data Scientist {n}", Domain.DATA_AI) for n in range(3)],
            *[(f"Account Executive {n}", Domain.SALES) for n in range(2)],
            ("Recruiter", Domain.HR),
        ],
    )
    body = (await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13")).json()
    assert body["pins"][0]["top_domains"] == ["engineering", "data_ai", "sales"]


async def test_pins_outside_the_viewport_are_excluded(
    client: AsyncClient, session: AsyncSession
) -> None:
    await seed_company(session, "Alpha Systems")
    await seed_company(session, "Beta Labs", city="Pune", state="Maharashtra", point=PUNE)

    body = (await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13")).json()
    assert [pin["company_slug"] for pin in body["pins"]] == ["alpha-systems"]


# --------------------------------------------------------------- filters


async def test_domain_filter_narrows_pins(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(
        session,
        "Alpha Systems",
        titles=[("Backend Engineer", Domain.ENGINEERING), ("Data Scientist", Domain.DATA_AI)],
    )
    body = (await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13&domain=data_ai")).json()
    assert body["total_jobs"] == 1


async def test_work_mode_filter(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(session, "Alpha Systems", work_mode=WorkMode.ONSITE)
    await seed_company(session, "Beta Labs", work_mode=WorkMode.HYBRID)

    body = (await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13&work_mode=hybrid")).json()
    assert [pin["company_slug"] for pin in body["pins"]] == ["beta-labs"]


async def test_has_salary_filter(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(session, "Alpha Systems", salary=False)
    await seed_company(session, "Beta Labs", salary=True)

    body = (await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13&has_salary=true")).json()
    assert [pin["company_slug"] for pin in body["pins"]] == ["beta-labs"]


async def test_old_jobs_are_hidden_by_default(client: AsyncClient, session: AsyncSession) -> None:
    """The brief's 30-day default. Visible in the UI, and reversible."""
    await seed_company(session, "Alpha Systems", posted_days_ago=90)

    hidden = (await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13")).json()
    assert hidden["pins"] == []

    revealed = (
        await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13&posted_within_days=0")
    ).json()
    assert len(revealed["pins"]) == 1


async def test_search_filter_matches_company_and_title(
    client: AsyncClient, session: AsyncSession
) -> None:
    await seed_company(session, "Alpha Systems", titles=[("Kubernetes SRE", Domain.ENGINEERING)])
    await seed_company(session, "Beta Labs", titles=[("Backend Engineer", Domain.ENGINEERING)])

    by_title = (await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13&q=kubernetes")).json()
    assert [pin["company_slug"] for pin in by_title["pins"]] == ["alpha-systems"]

    by_company = (await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13&q=beta")).json()
    assert [pin["company_slug"] for pin in by_company["pins"]] == ["beta-labs"]


def test_experience_band_overlaps_rather_than_contains() -> None:
    """A 3-7 year role belongs in both "2-5" and "5-8"."""
    assert JobFilters(experience_band="2-5").cache_key() != JobFilters().cache_key()


async def test_experience_band_keeps_unstated_jobs(
    client: AsyncClient, session: AsyncSession
) -> None:
    """Hiding every posting that forgot to state a band would gut the list."""
    await seed_company(session, "Alpha Systems")
    body = (
        await client.get(f"/api/v1/map/pins?bbox={BLR_BBOX}&zoom=13&experience_band=5-8")
    ).json()
    assert len(body["pins"]) == 1


# ------------------------------------------------------------------ bbox


@pytest.mark.parametrize(
    "bbox",
    ["1,2,3", "a,b,c,d", "200,10,210,20", "77.9,12.7,77.4,13.2", "77.4,13.2,77.9,12.7"],
)
async def test_malformed_bbox_is_rejected(client: AsyncClient, bbox: str) -> None:
    response = await client.get(f"/api/v1/map/pins?bbox={bbox}&zoom=12")
    assert response.status_code == 422


# --------------------------------------------------------------- company


async def test_company_detail_groups_by_domain(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(
        session,
        "Alpha Systems",
        titles=[
            ("Backend Engineer", Domain.ENGINEERING),
            ("Frontend Engineer", Domain.ENGINEERING),
            ("Data Scientist", Domain.DATA_AI),
        ],
    )
    body = (await client.get("/api/v1/companies/alpha-systems")).json()

    assert body["total_open_jobs"] == 3
    assert [(group["domain"], group["count"]) for group in body["groups"]] == [
        ("engineering", 2),
        ("data_ai", 1),
    ]
    # Never the third-party URL: the client must go through our redirect.
    assert body["groups"][0]["jobs"][0]["apply_path"].startswith("/api/v1/jobs/")


async def test_company_detail_404s_for_unknown_slug(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/companies/nope")).status_code == 404


async def test_company_location_filter_rejects_another_companys_office(
    client: AsyncClient, session: AsyncSession
) -> None:
    await seed_company(session, "Alpha Systems")
    beta = await seed_company(session, "Beta Labs", city="Pune", point=PUNE)
    beta_location = (
        await session.execute(
            sa.select(CompanyLocation.id).where(CompanyLocation.company_id == beta.id)
        )
    ).scalar_one()

    response = await client.get(f"/api/v1/companies/alpha-systems?location_id={beta_location}")
    assert response.status_code == 404


# ------------------------------------------------------------- apply flow


async def test_apply_redirects_to_the_source(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(session, "Alpha Systems")
    job_id = (await session.execute(sa.select(Job.id))).scalar_one()

    response = await client.get(f"/api/v1/jobs/{job_id}/apply")
    assert response.status_code == 302
    assert response.headers["location"].startswith("https://alpha-systems.example.invalid/")


async def test_apply_logs_the_click(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(session, "Alpha Systems")
    job_id = (await session.execute(sa.select(Job.id))).scalar_one()

    await client.get(f"/api/v1/jobs/{job_id}/apply", headers={"User-Agent": "pytest/1.0"})

    click = (await session.execute(sa.select(ApplyClick))).scalar_one()
    assert click.job_id == job_id
    assert click.user_id is None, "anonymous clicks are the common case"
    # Hashed, never stored raw: we want bot filtering, not fingerprinting.
    assert click.user_agent_hash is not None
    assert "pytest" not in click.user_agent_hash


async def test_apply_on_a_dead_link_is_410(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(session, "Alpha Systems")
    await session.execute(sa.update(Job).values(status=JobStatus.DEAD_LINK))

    job_id = (await session.execute(sa.select(Job.id))).scalar_one()
    assert (await client.get(f"/api/v1/jobs/{job_id}/apply")).status_code == 410


async def test_apply_on_a_missing_job_is_404(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/jobs/999999/apply")).status_code == 404


async def test_job_detail(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(session, "Alpha Systems")
    job_id = (await session.execute(sa.select(Job.id))).scalar_one()

    body = (await client.get(f"/api/v1/jobs/{job_id}")).json()
    assert body["company"]["slug"] == "alpha-systems"
    assert body["location"]["city"] == "Bengaluru"
    assert body["apply_path"] == f"/api/v1/jobs/{job_id}/apply"


# ------------------------------------------------------------------ meta


async def test_filters_meta_reports_facets(client: AsyncClient, session: AsyncSession) -> None:
    await seed_company(
        session,
        "Alpha Systems",
        titles=[("Backend Engineer", Domain.ENGINEERING), ("Data Scientist", Domain.DATA_AI)],
    )
    body = (await client.get("/api/v1/meta/filters")).json()

    assert body["total_jobs"] == 2
    assert body["total_companies"] == 1
    assert {facet["domain"] for facet in body["domains"]} == {"engineering", "data_ai"}
    assert body["cities"][0]["city"] == "Bengaluru"
    assert body["default_posted_within_days"] == 30


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("bangalore", "Bengaluru"),
        ("bombay", "Mumbai"),
        ("calcutta", "Kolkata"),
        ("gurgaon", "Gurugram"),
        ("trivandrum", "Thiruvananthapuram"),
    ],
)
async def test_place_search_resolves_aliases(
    client: AsyncClient, query: str, expected: str
) -> None:
    """The search box has to find Bengaluru when someone types "bangalore"."""
    body = (await client.get(f"/api/v1/search/places?q={query}")).json()
    assert expected in [place["name"] for place in body]


async def test_place_search_ranks_places_with_jobs_first(
    client: AsyncClient, session: AsyncSession
) -> None:
    await seed_company(session, "Alpha Systems")
    body = (await client.get("/api/v1/search/places?q=beng")).json()
    assert body[0]["name"] == "Bengaluru"
    assert body[0]["open_jobs"] == 1


async def test_place_search_finds_a_locality(client: AsyncClient) -> None:
    body = (await client.get("/api/v1/search/places?q=whitefield")).json()
    assert body[0]["kind"] == "locality"
    assert body[0]["zoom"] > 11, "a locality should zoom in further than a city"


async def test_place_search_ignores_an_empty_query(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/search/places?q=%20")).json() == []


async def test_role_search_ranks_by_openings(client: AsyncClient, session: AsyncSession) -> None:
    """The filter chips only cover 13 domains. Most of what people search for
    is a title, so the box has to offer those too, commonest first."""
    await seed_company(
        session,
        "Acme",
        titles=[("Backend Engineer", Domain.ENGINEERING), ("Data Engineer", Domain.DATA_AI)],
    )
    await seed_company(session, "Globex", titles=[("Backend Engineer", Domain.ENGINEERING)])

    response = await client.get("/api/v1/search/roles", params={"q": "engineer"})
    assert response.status_code == 200
    rows = response.json()
    assert [row["title"] for row in rows][:1] == ["Backend Engineer"]
    assert rows[0]["open_jobs"] == 2
    counts = [row["open_jobs"] for row in rows]
    assert counts == sorted(counts, reverse=True), "not ranked by openings"


async def test_role_search_groups_spelling_variants(
    client: AsyncClient, session: AsyncSession
) -> None:
    """Grouped on the normalized title, so one role is one suggestion rather
    than one per capitalisation."""
    await seed_company(session, "Acme", titles=[("Backend Engineer", Domain.ENGINEERING)])
    await seed_company(session, "Globex", titles=[("backend engineer", Domain.ENGINEERING)])

    rows = (await client.get("/api/v1/search/roles", params={"q": "backend"})).json()
    assert len(rows) == 1, "the same role suggested twice"
    assert rows[0]["open_jobs"] == 2


async def test_role_search_matches_the_middle_of_a_title(
    client: AsyncClient, session: AsyncSession
) -> None:
    """People type the distinctive word, not the start of the title."""
    await seed_company(session, "Acme", titles=[("Senior Flutter Developer", Domain.ENGINEERING)])
    rows = (await client.get("/api/v1/search/roles", params={"q": "flutter"})).json()
    assert [row["title"] for row in rows] == ["Senior Flutter Developer"]


async def test_role_search_needs_two_characters(client: AsyncClient) -> None:
    assert (await client.get("/api/v1/search/roles", params={"q": "e"})).status_code == 422


async def test_a_role_with_no_match_returns_nothing(client: AsyncClient) -> None:
    response = await client.get("/api/v1/search/roles", params={"q": "zzznotarolezzz"})
    assert response.status_code == 200
    assert response.json() == []


async def test_picking_a_role_narrows_the_pins(client: AsyncClient, session: AsyncSession) -> None:
    """The box sets `q`, which the pins endpoint already honoured. This pins
    that the two actually meet, which is the whole feature."""
    await seed_company(
        session,
        "Acme",
        titles=[("Backend Engineer", Domain.ENGINEERING), ("Product Designer", Domain.DESIGN)],
    )
    bbox = "68,6,98,37"
    everything = (await client.get("/api/v1/map/pins", params={"bbox": bbox, "zoom": 4})).json()
    narrowed = (
        await client.get("/api/v1/map/pins", params={"bbox": bbox, "zoom": 4, "q": "designer"})
    ).json()
    assert everything["total_jobs"] == 2
    assert narrowed["total_jobs"] == 1


async def test_role_search_also_reaches_jobs_by_company_name(
    client: AsyncClient, session: AsyncSession
) -> None:
    """`q` matches company as well as title, so typing an employer filters the
    map to them -- the search box is the only way to reach that."""
    await seed_company(session, "Zomato", titles=[("Backend Engineer", Domain.ENGINEERING)])
    await seed_company(session, "Swiggy", titles=[("Backend Engineer", Domain.ENGINEERING)])
    rows = (
        await client.get(
            "/api/v1/map/pins", params={"bbox": "68,6,98,37", "zoom": 4, "q": "zomato"}
        )
    ).json()
    assert rows["total_jobs"] == 1
