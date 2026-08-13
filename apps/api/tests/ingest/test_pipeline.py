"""The pipeline: fan-out, dedup, source-priority upgrades, and expiry."""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.enums import CrawlStatus, JobSource, JobStatus, WorkMode
from hiringmap.ingest.classify.classifier import Classifier
from hiringmap.ingest.geocode.geocoder import GazetteerProvider, Geocoder
from hiringmap.ingest.pipeline import IngestPipeline
from hiringmap.ingest.types import RawCompany, RawJob, RawLocation
from hiringmap.models import Company, CompanyLocation, CrawlRun, Job, JobSourceLink

ACME = RawCompany(name="Peregrine Payments Pvt Ltd", careers_url="https://peregrine.example/jobs")


class StubAdapter:
    """A source that yields whatever the test hands it."""

    def __init__(
        self,
        jobs: list[RawJob],
        *,
        name: str = "greenhouse",
        source: JobSource = JobSource.GREENHOUSE,
        target: str = "peregrine",
    ) -> None:
        self.name = name
        self.source = source
        self.priority = 30
        self.target = target
        self._jobs = jobs

    async def discover(self) -> AsyncIterator[RawJob]:
        for job in self._jobs:
            yield job


def make_job(
    title: str = "Senior Backend Engineer",
    *,
    source: JobSource = JobSource.GREENHOUSE,
    locations: list[RawLocation] | None = None,
    apply_url: str = "https://boards.greenhouse.io/peregrine/jobs/1",
    company: RawCompany = ACME,
    **kwargs: object,
) -> RawJob:
    if locations is None:
        locations = [
            RawLocation(raw="Whitefield, Bengaluru", locality="Whitefield", city="Bengaluru")
        ]
    return RawJob(
        source=source,
        company=company,
        title=title,
        apply_url=apply_url,
        source_url=apply_url,
        locations=locations,
        **kwargs,  # type: ignore[arg-type]
    )


def build_pipeline(session: AsyncSession) -> IngestPipeline:
    return IngestPipeline(
        session,
        Geocoder(session, providers=[GazetteerProvider()]),
        Classifier(session),
    )


async def run(session: AsyncSession, adapter: StubAdapter, *, at: dt.datetime | None = None):  # type: ignore[no-untyped-def]
    return await build_pipeline(session).ingest(
        adapter, run_started_at=at or dt.datetime.now(dt.UTC)
    )


async def count(session: AsyncSession, model: type) -> int:
    value: int = (await session.execute(sa.select(sa.func.count()).select_from(model))).scalar_one()
    return value


async def test_a_single_job_lands_as_company_location_and_job(session: AsyncSession) -> None:
    outcome = await run(session, StubAdapter([make_job()]))

    assert outcome.jobs_found == 1
    assert outcome.jobs_new == 1
    assert await count(session, Company) == 1
    assert await count(session, CompanyLocation) == 1
    assert await count(session, Job) == 1
    assert await count(session, JobSourceLink) == 1


async def test_company_slug_is_normalized(session: AsyncSession) -> None:
    """ "Peregrine Payments Pvt Ltd" and "Peregrine Payments" are one company."""
    await run(session, StubAdapter([make_job()]))
    await run(
        session,
        StubAdapter(
            [make_job(company=RawCompany(name="Peregrine Payments"), title="Data Analyst")]
        ),
    )
    assert await count(session, Company) == 1


async def test_a_job_in_two_cities_becomes_two_pins(session: AsyncSession) -> None:
    """Not a duplicate: the role exists in both places, and someone filtering
    to Pune has to see it."""
    job = make_job(
        locations=[
            RawLocation(raw="Bengaluru", city="Bengaluru"),
            RawLocation(raw="Pune", city="Pune"),
        ]
    )
    outcome = await run(session, StubAdapter([job]))

    assert outcome.jobs_found == 1
    assert outcome.jobs_new == 2
    fingerprints = (await session.execute(sa.select(Job.fingerprint))).scalars().all()
    assert len(set(fingerprints)) == 2


async def test_rerunning_the_same_board_creates_nothing_new(session: AsyncSession) -> None:
    adapter = StubAdapter([make_job()])
    await run(session, adapter)
    outcome = await run(session, adapter)

    assert outcome.jobs_new == 0
    assert outcome.jobs_updated == 1
    assert await count(session, Job) == 1


async def test_last_seen_at_advances_on_a_rerun(session: AsyncSession) -> None:
    adapter = StubAdapter([make_job()])
    await run(session, adapter)
    before = (await session.execute(sa.select(Job.last_seen_at))).scalar_one()
    await run(session, adapter)
    after = (await session.execute(sa.select(Job.last_seen_at))).scalar_one()
    assert after >= before


async def test_two_sources_collapse_onto_one_job(session: AsyncSession) -> None:
    """The reason source_job_id is not in the fingerprint."""
    await run(session, StubAdapter([make_job(source=JobSource.GREENHOUSE)]))
    await run(
        session,
        StubAdapter(
            [make_job(source=JobSource.ADZUNA, apply_url="https://adzuna.example/j/9")],
            name="adzuna",
            source=JobSource.ADZUNA,
        ),
    )

    assert await count(session, Job) == 1
    assert await count(session, JobSourceLink) == 2


async def test_a_lower_priority_source_does_not_steal_the_apply_url(
    session: AsyncSession,
) -> None:
    await run(session, StubAdapter([make_job(source=JobSource.GREENHOUSE)]))
    await run(
        session,
        StubAdapter(
            [make_job(source=JobSource.ADZUNA, apply_url="https://adzuna.example/j/9")],
            name="adzuna",
            source=JobSource.ADZUNA,
        ),
    )

    job = (await session.execute(sa.select(Job))).scalar_one()
    assert job.canonical_source is JobSource.GREENHOUSE
    assert "greenhouse" in job.apply_url


async def test_a_higher_priority_source_does_take_over(session: AsyncSession) -> None:
    await run(
        session,
        StubAdapter(
            [make_job(source=JobSource.ADZUNA, apply_url="https://adzuna.example/j/9")],
            name="adzuna",
            source=JobSource.ADZUNA,
        ),
    )
    await run(
        session,
        StubAdapter(
            [
                make_job(
                    source=JobSource.COMPANY_CAREERS,
                    apply_url="https://peregrine.example/jobs/1",
                )
            ],
            name="jsonld_careers",
            source=JobSource.COMPANY_CAREERS,
        ),
    )

    job = (await session.execute(sa.select(Job))).scalar_one()
    assert job.canonical_source is JobSource.COMPANY_CAREERS
    assert job.apply_url == "https://peregrine.example/jobs/1"
    assert await count(session, Job) == 1
    assert await count(session, JobSourceLink) == 2


async def test_jobs_outside_india_are_skipped(session: AsyncSession) -> None:
    job = make_job(
        title="Account Executive",
        locations=[
            RawLocation(raw="San Francisco, CA, United States", city="San Francisco", country="US")
        ],
    )
    outcome = await run(session, StubAdapter([job]))
    assert outcome.jobs_skipped == 1
    assert await count(session, Job) == 0


async def test_an_unplaceable_location_is_skipped(session: AsyncSession) -> None:
    """A job we cannot put on a map is no use to a map product."""
    job = make_job(locations=[RawLocation(raw="Atlantis", city="Atlantis")])
    outcome = await run(session, StubAdapter([job]))
    assert outcome.jobs_skipped == 1


async def test_remote_role_is_kept_when_the_company_hires_in_india(
    session: AsyncSession,
) -> None:
    jobs = [
        make_job(title="Backend Engineer"),
        make_job(
            title="Staff Product Designer",
            locations=[RawLocation(raw="Remote", is_remote=True)],
            work_mode=WorkMode.REMOTE,
            apply_url="https://boards.greenhouse.io/peregrine/jobs/2",
        ),
    ]
    await run(session, StubAdapter(jobs))

    designer = (
        await session.execute(sa.select(Job).where(Job.title == "Staff Product Designer"))
    ).scalar_one()
    assert designer.work_mode is WorkMode.REMOTE
    assert designer.location_id is None, "remote roles get no pin"


async def test_remote_role_is_dropped_when_the_company_has_no_india_presence(
    session: AsyncSession,
) -> None:
    """Otherwise every US company's remote board becomes an Indian job."""
    job = make_job(
        title="Staff Product Designer",
        locations=[RawLocation(raw="Remote", is_remote=True)],
        work_mode=WorkMode.REMOTE,
    )
    outcome = await run(session, StubAdapter([job]))
    assert outcome.jobs_skipped == 1
    assert await count(session, Job) == 0


async def test_a_remote_flagged_job_with_an_office_is_hybrid(session: AsyncSession) -> None:
    job = make_job(work_mode=WorkMode.REMOTE)
    await run(session, StubAdapter([job]))
    stored = (await session.execute(sa.select(Job))).scalar_one()
    assert stored.work_mode is WorkMode.HYBRID
    assert stored.location_id is not None


async def test_experience_is_recovered_from_the_description(session: AsyncSession) -> None:
    job = make_job(description_text="We want someone with 5-8 years of experience.")
    await run(session, StubAdapter([job]))
    stored = (await session.execute(sa.select(Job))).scalar_one()
    assert stored.experience_min_years == 5
    assert stored.experience_max_years == 8


async def test_the_snippet_is_capped(session: AsyncSession) -> None:
    job = make_job(description_text="word " * 500)
    await run(session, StubAdapter([job]))
    stored = (await session.execute(sa.select(Job))).scalar_one()
    assert stored.description_snippet is not None
    assert len(stored.description_snippet) <= 500


async def test_domain_is_classified(session: AsyncSession) -> None:
    await run(session, StubAdapter([make_job(title="Machine Learning Engineer")]))
    stored = (await session.execute(sa.select(Job))).scalar_one()
    assert stored.domain.value == "data_ai"


async def test_offices_are_deduplicated_across_jobs(session: AsyncSession) -> None:
    jobs = [
        make_job(title="Backend Engineer", apply_url="https://x.example/1"),
        make_job(title="Frontend Engineer", apply_url="https://x.example/2"),
        make_job(title="Data Engineer", apply_url="https://x.example/3"),
    ]
    await run(session, StubAdapter(jobs))
    assert await count(session, CompanyLocation) == 1
    assert await count(session, Job) == 3


async def test_a_job_missed_once_stays_active(session: AsyncSession) -> None:
    """One missed run is not enough. Boards flap."""
    first_run = dt.datetime.now(dt.UTC) - dt.timedelta(hours=2)
    await run(session, StubAdapter([make_job()]), at=first_run)
    session.add(
        CrawlRun(
            adapter="greenhouse",
            target="peregrine",
            started_at=first_run,
            status=CrawlStatus.SUCCESS,
        )
    )
    await session.flush()

    await run(session, StubAdapter([]), at=dt.datetime.now(dt.UTC))
    stored = (await session.execute(sa.select(Job))).scalar_one()
    assert stored.status is JobStatus.ACTIVE


async def test_a_job_missed_twice_expires(session: AsyncSession) -> None:
    long_ago = dt.datetime.now(dt.UTC) - dt.timedelta(days=3)
    outcome = await run(session, StubAdapter([make_job()]), at=long_ago)
    covered = outcome.company_ids
    assert covered, "the run must record which companies it covered"

    # Two later completed runs of the same target that did not see the job,
    # recording coverage the way the runner does.
    for offset in (2, 1):
        session.add(
            CrawlRun(
                adapter="greenhouse",
                target="peregrine",
                started_at=dt.datetime.now(dt.UTC) - dt.timedelta(days=offset),
                status=CrawlStatus.SUCCESS,
                company_ids=covered,
            )
        )
    await session.flush()
    await session.execute(sa.update(Job).values(last_seen_at=long_ago))

    final = await run(session, StubAdapter([]), at=dt.datetime.now(dt.UTC))
    await session.refresh(stored_job := (await session.execute(sa.select(Job))).scalar_one())
    assert stored_job.status is JobStatus.EXPIRED
    assert final.jobs_expired == 1


async def test_one_broken_job_does_not_abort_the_board(session: AsyncSession) -> None:
    good = make_job(title="Backend Engineer", apply_url="https://x.example/1")
    broken = make_job(title="x" * 5000, apply_url="https://x.example/2")
    outcome = await run(session, StubAdapter([good, broken]))

    assert await count(session, Job) >= 1
    assert outcome.jobs_new >= 1


async def test_a_second_crawl_with_a_warm_cache_creates_nothing(
    session: AsyncSession,
) -> None:
    """The check that catches fingerprint instability.

    Everything the fingerprint depends on -- normalized company, title, and the
    geocoder's resolved city -- has to be identical on a cold and a warm run.
    When it was not, a rerun silently doubled the corpus and expired the
    originals.
    """
    jobs = [
        make_job(title="Backend Engineer", apply_url="https://x.example/1"),
        make_job(
            title="Data Scientist",
            apply_url="https://x.example/2",
            # City-first, the ordering that used to break on a warm cache.
            locations=[
                RawLocation(raw="Bengaluru, Whitefield", locality="Bengaluru", city="Whitefield")
            ],
        ),
        make_job(
            title="Platform Engineer",
            apply_url="https://x.example/3",
            locations=[RawLocation(raw="Hyderabad", city="Hyderabad")],
        ),
    ]

    first = await run(session, StubAdapter(jobs))
    total = await count(session, Job)
    assert first.jobs_new == total

    second = await run(session, StubAdapter(jobs))
    assert second.jobs_new == 0
    assert second.jobs_expired == 0
    assert await count(session, Job) == total


async def test_a_us_remote_role_is_not_kept_for_an_india_company(
    session: AsyncSession,
) -> None:
    """Regression: "the company also hires in India" was too weak on its own.

    A US firm with a Bengaluru office lists "Remote - California", and those
    were landing on Indian company pages as if an Indian candidate could take
    them. A remote posting that names an unresolvable place is naming somewhere
    that is not here.
    """
    jobs = [
        make_job(title="Backend Engineer", apply_url="https://x.example/1"),
        make_job(
            title="Sales Engineer, SLED",
            apply_url="https://x.example/2",
            locations=[RawLocation(raw="Remote - California", city="California", is_remote=True)],
            work_mode=WorkMode.REMOTE,
        ),
    ]
    outcome = await run(session, StubAdapter(jobs))

    titles = (await session.execute(sa.select(Job.title))).scalars().all()
    assert titles == ["Backend Engineer"]
    assert outcome.jobs_skipped == 1


async def test_an_unqualified_remote_role_is_kept_for_an_india_company(
    session: AsyncSession,
) -> None:
    """A bare "Remote" on a company that hires here is ours to show."""
    jobs = [
        make_job(title="Backend Engineer", apply_url="https://x.example/1"),
        make_job(
            title="Staff Designer",
            apply_url="https://x.example/2",
            locations=[RawLocation(raw="Remote", is_remote=True)],
            work_mode=WorkMode.REMOTE,
        ),
    ]
    await run(session, StubAdapter(jobs))
    titles = set((await session.execute(sa.select(Job.title))).scalars().all())
    assert titles == {"Backend Engineer", "Staff Designer"}


async def test_a_remote_role_naming_a_foreign_country_is_dropped(
    session: AsyncSession,
) -> None:
    """Greenhouse writes "Remote - USA" and "Remote - Germany". The country is
    right there in the string, so there is no need to guess from the title."""
    jobs = [
        make_job(title="Backend Engineer", apply_url="https://x.example/1"),
        make_job(
            title="Principal Sales Engineer",
            apply_url="https://x.example/2",
            locations=[RawLocation(raw="Remote - USA", country="US", is_remote=True)],
            work_mode=WorkMode.REMOTE,
        ),
    ]
    await run(session, StubAdapter(jobs))
    titles = (await session.execute(sa.select(Job.title))).scalars().all()
    assert titles == ["Backend Engineer"]
