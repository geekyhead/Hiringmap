"""Re-deriving identities in place, after normalize_company changes.

The dangerous part is not the arithmetic, it is the delete order: jobs cascade
from companies and unpin from locations, so a merge done in the wrong sequence
loses rows quietly rather than failing.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.enums import JobSource, JobStatus
from hiringmap.fingerprint import job_fingerprint, slugify
from hiringmap.scripts.reslug import display_name_rank, reslug


async def _company(session: AsyncSession, name: str, slug: str) -> int:
    return int(
        (
            await session.execute(
                sa.text(
                    "INSERT INTO companies (slug, name, created_at, updated_at) "
                    "VALUES (:s, :n, now(), now()) RETURNING id"
                ),
                {"s": slug, "n": name},
            )
        ).scalar_one()
    )


async def _location(session: AsyncSession, company_id: int, label: str, city: str) -> int:
    return int(
        (
            await session.execute(
                sa.text(
                    "INSERT INTO company_locations "
                    "(company_id, label, city, city_normalized, geom, geocode_confidence, "
                    " is_hq, created_at) "
                    "VALUES (:c, :l, :city, :city, "
                    "  ST_SetSRID(ST_MakePoint(77.6, 12.97), 4326)::geography, 'city', "
                    "  false, now()) RETURNING id"
                ),
                {"c": company_id, "l": label, "city": city},
            )
        ).scalar_one()
    )


async def _job(
    session: AsyncSession,
    company_id: int,
    location_id: int,
    title: str,
    fingerprint: str,
    source: JobSource = JobSource.JSEARCH,
) -> int:
    return int(
        (
            await session.execute(
                sa.text(
                    "INSERT INTO jobs (fingerprint, company_id, location_id, title, "
                    "  title_normalized, domain, status, canonical_source, apply_url, "
                    "  first_seen_at, last_seen_at, created_at, updated_at) "
                    "VALUES (:f, :c, :l, :t, :t, 'engineering', :status, :src, "
                    "  'https://example.com/a', now(), now(), now(), now()) RETURNING id"
                ),
                {
                    "f": fingerprint,
                    "c": company_id,
                    "l": location_id,
                    "t": title,
                    "status": JobStatus.ACTIVE.value,
                    "src": source.value,
                },
            )
        ).scalar_one()
    )


async def test_a_portal_named_company_merges_into_the_employer(session: AsyncSession) -> None:
    """ "Hitachi Careers" and "Hitachi" are one company. The jobs of both have
    to survive the merge -- jobs.company_id cascades, so deleting the loser
    before moving them would take them with it."""
    portal = await _company(session, "Hitachi Careers", "hitachi-careers")
    real = await _company(session, "Hitachi", "hitachi")
    portal_location = await _location(session, portal, "Bengaluru", "Bengaluru")
    real_location = await _location(session, real, "Pune", "Pune")
    await _job(session, portal, portal_location, "Backend Engineer", "old-one")
    await _job(session, real, real_location, "Data Analyst", "old-two")

    report = await reslug(session)
    assert report.companies_merged == 1

    rows = (
        await session.execute(
            sa.text(
                "SELECT c.slug, c.name, count(j.id) AS jobs FROM companies c "
                "JOIN jobs j ON j.company_id = c.id GROUP BY 1, 2"
            )
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].slug == "hitachi"
    # The employer's name wins, not the portal's.
    assert rows[0].name == "Hitachi"
    assert rows[0].jobs == 2


async def test_fingerprints_are_rewritten_so_the_next_crawl_matches(
    session: AsyncSession,
) -> None:
    """The whole point. A fingerprint embeds the normalised company name, so
    rows written under the old rules can never be matched by a new crawl and
    would be inserted a second time."""
    company = await _company(session, "Amazon.com", "amazon-com")
    location = await _location(session, company, "Bengaluru", "Bengaluru")
    await _job(session, company, location, "SDE II", "stale-fingerprint")

    await reslug(session)

    stored = (await session.execute(sa.text("SELECT fingerprint FROM jobs"))).scalar_one()
    assert stored == job_fingerprint("Amazon", "SDE II", "Bengaluru")


async def test_a_shared_location_label_folds_without_unpinning_the_job(
    session: AsyncSession,
) -> None:
    """(company_id, label) is unique, so the duplicate location must go -- but
    jobs.location_id is ON DELETE SET NULL, so its jobs have to move first or
    they drop off the map entirely."""
    portal = await _company(session, "Gartner Careers", "gartner-careers")
    real = await _company(session, "Gartner", "gartner")
    portal_location = await _location(session, portal, "Bengaluru", "Bengaluru")
    await _location(session, real, "Bengaluru", "Bengaluru")
    await _job(session, portal, portal_location, "Analyst", "old")

    report = await reslug(session)
    assert report.locations_merged == 1

    row = (await session.execute(sa.text("SELECT location_id, company_id FROM jobs"))).one()
    assert row.location_id is not None, "job was unpinned by the location merge"
    surviving = (
        await session.execute(sa.text("SELECT count(*) FROM company_locations"))
    ).scalar_one()
    assert surviving == 1


async def test_a_true_duplicate_keeps_the_better_source(session: AsyncSession) -> None:
    """Once both companies normalise the same, the same title in the same city
    is one opening. The pipeline treats a lower SOURCE_PRIORITY as better, and
    so must this."""
    portal = await _company(session, "Amazon.com", "amazon-com")
    real = await _company(session, "Amazon", "amazon")
    portal_location = await _location(session, portal, "Bengaluru", "Bengaluru")
    real_location = await _location(session, real, "Bengaluru", "Bengaluru")
    await _job(session, portal, portal_location, "SDE II", "a", source=JobSource.JSEARCH)
    await _job(session, real, real_location, "SDE II", "b", source=JobSource.GREENHOUSE)

    report = await reslug(session)
    assert report.duplicate_jobs_merged == 1

    source = (
        await session.execute(sa.text("SELECT canonical_source::text FROM jobs"))
    ).scalar_one()
    assert source == JobSource.GREENHOUSE.value


async def test_running_twice_changes_nothing(session: AsyncSession) -> None:
    company = await _company(session, "Hitachi Careers", "hitachi-careers")
    location = await _location(session, company, "Bengaluru", "Bengaluru")
    await _job(session, company, location, "Backend Engineer", "old")

    first = await reslug(session)
    assert not first.clean
    second = await reslug(session)
    assert second.clean, "reslug is not idempotent"


@pytest.mark.parametrize(
    ("candidates", "expected"),
    [
        (["Hitachi Careers", "Hitachi"], "Hitachi"),
        (["Amazon.com", "Amazon"], "Amazon"),
        # Length alone would pick the shorter "Hilti Careers" here.
        (["Hilti Careers", "Hilti Corporation"], "Hilti Corporation"),
        (["lenskart.com", "Lenskart"], "Lenskart"),
    ],
)
def test_the_employer_name_beats_the_portal_name(candidates: list[str], expected: str) -> None:
    assert sorted(candidates, key=display_name_rank)[0] == expected


def test_slug_follows_the_chosen_name() -> None:
    assert slugify("Hitachi Careers") == slugify("Hitachi") == "hitachi"
