"""The seed script has to be safe to run twice."""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.enums import JobSource, WorkMode
from hiringmap.models import Company, CompanyLocation, Job
from hiringmap.scripts.seed import SEED_COMPANIES, seed


async def _counts(session: AsyncSession) -> tuple[int, int, int]:
    async def count(model: type[Company] | type[CompanyLocation] | type[Job]) -> int:
        value: int = (
            await session.execute(sa.select(sa.func.count()).select_from(model))
        ).scalar_one()
        return value

    return await count(Company), await count(CompanyLocation), await count(Job)


async def test_seed_loads_expected_volume(session: AsyncSession) -> None:
    result = await seed(session)
    companies, locations, jobs = await _counts(session)

    assert companies == len(SEED_COMPANIES)
    assert locations == sum(len(c.locations) for c in SEED_COMPANIES)
    assert jobs == sum(len(c.jobs) for c in SEED_COMPANIES)
    assert result["jobs_new"] == jobs


async def test_seed_is_idempotent(session: AsyncSession) -> None:
    await seed(session)
    first = await _counts(session)

    result = await seed(session)
    second = await _counts(session)

    assert first == second
    assert result["jobs_new"] == 0


async def test_seed_spans_at_least_six_metros(session: AsyncSession) -> None:
    await seed(session)
    cities = (
        (await session.execute(sa.select(sa.distinct(CompanyLocation.city_normalized))))
        .scalars()
        .all()
    )
    assert len({c for c in cities if c}) >= 6


async def test_every_seeded_job_is_marked_as_seed_data(session: AsyncSession) -> None:
    """Nothing here may ever be mistaken for a real posting."""
    await seed(session)
    sources = (await session.execute(sa.select(sa.distinct(Job.canonical_source)))).scalars().all()
    assert set(sources) == {JobSource.SEED}

    urls = (await session.execute(sa.select(Job.apply_url))).scalars().all()
    assert all(".invalid/" in url for url in urls)


async def test_remote_seed_jobs_have_no_pin(session: AsyncSession) -> None:
    await seed(session)
    orphan_onsite = (
        await session.execute(
            sa.select(sa.func.count())
            .select_from(Job)
            .where(Job.work_mode != WorkMode.REMOTE, Job.location_id.is_(None))
        )
    ).scalar_one()
    assert orphan_onsite == 0

    remote_with_pin = (
        await session.execute(
            sa.select(sa.func.count())
            .select_from(Job)
            .where(Job.work_mode == WorkMode.REMOTE, Job.location_id.is_not(None))
        )
    ).scalar_one()
    assert remote_with_pin == 0
