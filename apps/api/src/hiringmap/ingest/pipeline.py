"""normalize -> classify -> geocode -> fingerprint -> dedupe -> upsert.

The only place in the codebase that writes job data. Adapters produce
``RawJob``; everything after that happens here, once, the same way for every
source.

Dedup is the interesting part. A fingerprint is company + title + city, with no
source identity in it, so the same opening arriving from Greenhouse and from an
aggregator collides on purpose. On collision we keep the row and upgrade its
``apply_url`` only if the newcomer outranks the incumbent source. Both sources
are recorded in ``job_sources`` either way.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy import CursorResult
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Executable

from hiringmap.config import Settings, get_settings
from hiringmap.enums import (
    SOURCE_PRIORITY,
    CrawlStatus,
    GeocodeConfidence,
    JobStatus,
    WorkMode,
)
from hiringmap.fingerprint import job_fingerprint, normalize, normalize_title, slugify
from hiringmap.ingest.classify.classifier import Classifier
from hiringmap.ingest.extract import parse_experience
from hiringmap.ingest.geocode.geocoder import Geocoder, GeocodeResult
from hiringmap.ingest.html import to_snippet
from hiringmap.ingest.protocol import SourceAdapter
from hiringmap.ingest.types import IngestOutcome, RawJob, RawLocation
from hiringmap.logging import get_logger
from hiringmap.models import Company, CompanyLocation, CrawlRun, Job, JobSourceLink

log = get_logger(__name__)

INDIA = "IN"


@dataclass(slots=True)
class _CompanyBatch:
    """One adapter target's worth of jobs, buffered so remote roles can be
    decided after we know whether the company hires in India at all."""

    company_name: str
    jobs: list[RawJob] = field(default_factory=list)


class IngestPipeline:
    def __init__(
        self,
        session: AsyncSession,
        geocoder: Geocoder,
        classifier: Classifier,
        settings: Settings | None = None,
    ) -> None:
        self._session = session
        self._geocoder = geocoder
        self._classifier = classifier
        self._settings = settings or get_settings()
        self._company_cache: dict[str, int] = {}
        self._location_cache: dict[tuple[int, str], int] = {}

    async def ingest(self, adapter: SourceAdapter, *, run_started_at: dt.datetime) -> IngestOutcome:
        outcome = IngestOutcome()
        batches: dict[str, _CompanyBatch] = {}

        async for raw in adapter.discover():
            outcome.jobs_found += 1
            key = slugify(raw.company.name)
            batches.setdefault(key, _CompanyBatch(raw.company.name)).jobs.append(raw)

        for slug, batch in batches.items():
            try:
                # SAVEPOINT per company. Without it, one failed statement
                # aborts the whole transaction and every later statement in
                # this session fails with "current transaction is aborted",
                # turning one bad row into a dead run.
                async with self._session.begin_nested():
                    await self._ingest_company(slug, batch, adapter, outcome)
            except Exception as exc:
                log.warning(
                    "ingest.company_failed", adapter=adapter.name, company=slug, error=str(exc)
                )
                outcome.record_error("upsert", str(exc), target=slug)

        # Runs even when the board came back empty -- that is precisely when
        # jobs need expiring.
        await self._expire_missed(adapter, run_started_at, outcome)
        outcome.company_ids = sorted(self._company_cache.values())
        return outcome

    async def _ingest_company(
        self,
        slug: str,
        batch: _CompanyBatch,
        adapter: SourceAdapter,
        outcome: IngestOutcome,
    ) -> None:
        first = batch.jobs[0]
        company_id, created = await self._upsert_company(slug, first)
        if created:
            outcome.companies_new += 1

        # Resolve every physical location once, before deciding what to do with
        # remote roles. A remote posting on a board with no Indian office is
        # somebody else's remote job, not ours.
        resolved: dict[str, GeocodeResult] = {}
        for raw in batch.jobs:
            for location in raw.locations:
                if location.is_remote and location.city is None:
                    continue
                if location.country is not None and location.country != INDIA:
                    continue
                if location.raw in resolved:
                    continue
                result = await self._geocoder.geocode(location, jitter_key=batch.company_name)
                if result is not None:
                    resolved[location.raw] = result

        has_india_presence = bool(resolved)

        for raw in batch.jobs:
            try:
                # SAVEPOINT per job, for the same reason: one unparseable
                # posting must cost exactly that posting.
                async with self._session.begin_nested():
                    await self._ingest_job(
                        raw,
                        company_id=company_id,
                        resolved=resolved,
                        has_india_presence=has_india_presence,
                        adapter=adapter,
                        outcome=outcome,
                    )
            except Exception as exc:
                log.warning("ingest.job_failed", title=raw.title, error=str(exc))
                outcome.record_error("upsert", str(exc), target=raw.title[:100])

    async def _ingest_job(
        self,
        raw: RawJob,
        *,
        company_id: int,
        resolved: dict[str, GeocodeResult],
        has_india_presence: bool,
        adapter: SourceAdapter,
        outcome: IngestOutcome,
    ) -> None:
        title_normalized = normalize_title(raw.title)
        classification = await self._classifier.classify(
            title_normalized, department=raw.department
        )
        snippet = to_snippet(raw.description_text)
        experience_min, experience_max = (
            (raw.experience_min_years, raw.experience_max_years)
            if raw.experience_min_years is not None
            else parse_experience(raw.title, raw.description_text)
        )

        placements = self._placements(raw, resolved, has_india_presence)
        if not placements:
            outcome.jobs_skipped += 1
            return

        for geocoded, work_mode in placements:
            location_id: int | None = None
            city_for_fingerprint: str | None = None
            if geocoded is not None:
                location_id, created = await self._upsert_location(company_id, geocoded)
                if created:
                    outcome.locations_new += 1
                city_for_fingerprint = geocoded.city

            fingerprint = job_fingerprint(raw.company.name, raw.title, city_for_fingerprint)
            was_new = await self._upsert_job(
                raw,
                fingerprint=fingerprint,
                company_id=company_id,
                location_id=location_id,
                title_normalized=title_normalized,
                domain=classification.domain,
                sub_domain=classification.sub_domain,
                snippet=snippet,
                work_mode=work_mode,
                experience_min=experience_min,
                experience_max=experience_max,
                adapter=adapter,
            )
            if was_new:
                outcome.jobs_new += 1
            else:
                outcome.jobs_updated += 1

    def _placements(
        self,
        raw: RawJob,
        resolved: dict[str, GeocodeResult],
        has_india_presence: bool,
    ) -> list[tuple[GeocodeResult | None, WorkMode]]:
        """Where this posting should appear, and how it should be labelled.

        One entry per pin. A role advertised in two cities becomes two rows,
        because on a map it genuinely exists in both and a candidate filtering
        to one of them must see it. Their fingerprints differ by city.
        """
        placements: list[tuple[GeocodeResult | None, WorkMode]] = []
        seen: set[str] = set()

        for location in raw.locations:
            geocoded = resolved.get(location.raw)
            if geocoded is None:
                continue
            key = f"{geocoded.city}|{geocoded.locality}"
            if key in seen:
                continue
            seen.add(key)
            placements.append((geocoded, self._work_mode(raw, location)))

        if placements:
            return placements

        # No physical pin. Remote roles are kept without one; anything else is
        # a job we cannot place on a map, which is the entire product.
        if raw.is_remote and self._is_indian_remote(raw, has_india_presence):
            return [(None, WorkMode.REMOTE)]
        return []

    def _is_indian_remote(self, raw: RawJob, has_india_presence: bool) -> bool:
        """Whether a remote posting is one an Indian candidate can take.

        "The company also hires in India" is too weak on its own: a US firm
        with a Bengaluru office lists "Remote - California" and "Enterprise,
        West", and those were landing on Indian company pages. A posting that
        names a place we could not resolve is naming somewhere that is not
        here, so it only survives if it names India or names nowhere at all.
        """
        # The country is usually right there in the string -- Greenhouse writes
        # "Remote - USA" and "Remote - Germany" -- so believe it before
        # falling back to anything softer.
        if any(
            location.country is not None and location.country != INDIA for location in raw.locations
        ):
            return False
        if self._mentions_india(raw):
            return True
        if not has_india_presence:
            return False
        return all(location.city is None for location in raw.locations)

    @staticmethod
    def _mentions_india(raw: RawJob) -> bool:
        haystack = " ".join([normalize(loc.raw) for loc in raw.locations] + [normalize(raw.title)])
        return "india" in haystack

    @staticmethod
    def _work_mode(raw: RawJob, location: RawLocation) -> WorkMode:
        if raw.work_mode is not None:
            # A remote-flagged posting that still names an office is hybrid in
            # everything but name, and belongs on the map.
            if raw.work_mode is WorkMode.REMOTE and location.city is not None:
                return WorkMode.HYBRID
            return raw.work_mode
        if location.is_remote:
            return WorkMode.HYBRID if location.city else WorkMode.REMOTE
        return WorkMode.ONSITE

    async def _upsert_company(self, slug: str, raw: RawJob) -> tuple[int, bool]:
        cached = self._company_cache.get(slug)
        if cached is not None:
            return cached, False

        company = raw.company
        statement: Executable = (
            insert(Company)
            .values(
                name=company.name,
                slug=slug,
                website=company.website,
                careers_url=company.careers_url,
                industry=company.industry,
                linkedin_url=company.linkedin_url,
            )
            .on_conflict_do_update(
                index_elements=["slug"],
                # COALESCE keeps whatever we already knew. A later source
                # filling a gap is an improvement; overwriting a good value
                # with a null is not.
                set_={
                    "website": sa.func.coalesce(Company.website, company.website),
                    "careers_url": sa.func.coalesce(Company.careers_url, company.careers_url),
                    "industry": sa.func.coalesce(Company.industry, company.industry),
                    "linkedin_url": sa.func.coalesce(Company.linkedin_url, company.linkedin_url),
                    "updated_at": sa.func.now(),
                },
            )
            .returning(Company.id, sa.literal_column("xmax = 0").label("inserted"))
        )
        company_id, inserted = (await self._session.execute(statement)).one()
        self._company_cache[slug] = company_id
        return company_id, bool(inserted)

    async def _upsert_location(self, company_id: int, geocoded: GeocodeResult) -> tuple[int, bool]:
        cache_key = (company_id, geocoded.label)
        cached = self._location_cache.get(cache_key)
        if cached is not None:
            return cached, False

        confidence_type = CompanyLocation.__table__.c.geocode_confidence.type
        point = sa.func.ST_GeogFromText(f"SRID=4326;POINT({geocoded.lng} {geocoded.lat})")
        statement: Executable = (
            insert(CompanyLocation)
            .values(
                company_id=company_id,
                label=geocoded.label,
                locality=geocoded.locality,
                city=geocoded.city,
                city_normalized=geocoded.city,
                state=geocoded.state,
                geom=point,
                geocode_confidence=geocoded.confidence,
                geocode_source=geocoded.provider,
            )
            .on_conflict_do_update(
                constraint="uq_company_locations_company_id_label",
                set_={
                    # Only ever improve precision. A later city-level hit must
                    # not blur an exact one we already have.
                    "geom": sa.case(
                        (
                            CompanyLocation.geocode_confidence == GeocodeConfidence.CITY.value,
                            point,
                        ),
                        else_=CompanyLocation.geom,
                    ),
                    "geocode_confidence": sa.case(
                        (
                            CompanyLocation.geocode_confidence == GeocodeConfidence.CITY.value,
                            sa.literal(geocoded.confidence, confidence_type),
                        ),
                        else_=CompanyLocation.geocode_confidence,
                    ),
                },
            )
            .returning(CompanyLocation.id, sa.literal_column("xmax = 0").label("inserted"))
        )
        location_id, inserted = (await self._session.execute(statement)).one()
        self._location_cache[cache_key] = location_id
        return location_id, bool(inserted)

    async def _upsert_job(
        self,
        raw: RawJob,
        *,
        fingerprint: str,
        company_id: int,
        location_id: int | None,
        title_normalized: str,
        domain: object,
        sub_domain: str | None,
        snippet: str | None,
        work_mode: WorkMode,
        experience_min: int | None,
        experience_max: int | None,
        adapter: SourceAdapter,
    ) -> bool:
        now = sa.func.now()
        priority = SOURCE_PRIORITY[raw.source]
        posted_at = raw.posted_at
        expires_at = (
            posted_at + dt.timedelta(days=self._settings.job_hard_ttl_days)
            if posted_at is not None
            else None
        )
        salary = raw.salary

        # Only a strictly better source may take over apply_url and
        # canonical_source. Equal priority leaves the incumbent alone, so
        # re-running an adapter never churns the row.
        source_type = Job.__table__.c.canonical_source.type
        has_experience = sa.or_(
            Job.experience_min_years.is_not(None), Job.experience_max_years.is_not(None)
        )
        has_salary = sa.or_(Job.salary_min.is_not(None), Job.salary_max.is_not(None))
        outranks = sa.case(
            *[
                (Job.canonical_source == source.value, sa.literal(priority < existing))
                for source, existing in SOURCE_PRIORITY.items()
            ],
            else_=sa.literal(True),
        )

        statement: Executable = (
            insert(Job)
            .values(
                company_id=company_id,
                location_id=location_id,
                title=raw.title,
                title_normalized=title_normalized,
                domain=domain,
                sub_domain=sub_domain,
                employment_type=raw.employment_type,
                experience_min_years=experience_min,
                experience_max_years=experience_max,
                work_mode=work_mode,
                salary_min=salary.min_amount if salary else None,
                salary_max=salary.max_amount if salary else None,
                salary_currency=salary.currency if salary else None,
                salary_period=salary.period if salary else None,
                description_snippet=snippet,
                apply_url=raw.apply_url,
                canonical_source=raw.source,
                source_job_id=raw.source_job_id,
                fingerprint=fingerprint,
                posted_at=posted_at,
                expires_at=expires_at,
                status=JobStatus.ACTIVE,
            )
            .on_conflict_do_update(
                index_elements=["fingerprint"],
                set_={
                    "last_seen_at": now,
                    "updated_at": now,
                    "status": JobStatus.ACTIVE.value,
                    "apply_url": sa.case(
                        (outranks, sa.literal(raw.apply_url)), else_=Job.apply_url
                    ),
                    # The literal must carry the column's enum type or Postgres
                    # refuses the CASE: "types job_source and character varying
                    # cannot be matched".
                    "canonical_source": sa.case(
                        (outranks, sa.literal(raw.source, source_type)),
                        else_=Job.canonical_source,
                    ),
                    "title": sa.case((outranks, sa.literal(raw.title)), else_=Job.title),
                    # Facts we merely learn more about: fill gaps, never erase.
                    "location_id": sa.func.coalesce(Job.location_id, location_id),
                    "description_snippet": sa.func.coalesce(Job.description_snippet, snippet),
                    "posted_at": sa.func.coalesce(Job.posted_at, posted_at),
                    "expires_at": sa.func.coalesce(Job.expires_at, expires_at),
                    # Ranges merge as a unit. Coalescing the ends
                    # independently can pair an existing min of 8 with an
                    # incoming max of 5 and violate the ordering constraint.
                    "experience_min_years": sa.case(
                        (has_experience, Job.experience_min_years), else_=experience_min
                    ),
                    "experience_max_years": sa.case(
                        (has_experience, Job.experience_max_years), else_=experience_max
                    ),
                    "salary_min": sa.case(
                        (has_salary, Job.salary_min),
                        else_=salary.min_amount if salary else None,
                    ),
                    "salary_max": sa.case(
                        (has_salary, Job.salary_max),
                        else_=salary.max_amount if salary else None,
                    ),
                },
            )
            .returning(Job.id, sa.literal_column("xmax = 0").label("inserted"))
        )
        job_id, inserted = (await self._session.execute(statement)).one()

        await self._session.execute(
            insert(JobSourceLink)
            .values(
                job_id=job_id,
                source=raw.source,
                source_url=raw.source_url,
                source_job_id=raw.source_job_id,
            )
            .on_conflict_do_update(
                index_elements=["job_id", "source", sa.text("coalesce(source_job_id, '')")],
                set_={"seen_at": now, "source_url": raw.source_url},
            )
        )
        return bool(inserted)

    async def _expire_missed(
        self,
        adapter: SourceAdapter,
        run_started_at: dt.datetime,
        outcome: IngestOutcome,
    ) -> None:
        """Expire jobs this source has now missed twice in a row.

        "Twice" is measured against the previous completed run of the same
        target rather than a counter column: a job whose ``last_seen_at``
        predates that run was absent from it and from this one.

        Scoped to the companies this run covered plus the ones the previous run
        covered. Without the second set, a board that drops to zero open roles
        would expire nothing, because there would be no company to check.
        """
        previous = (
            await self._session.execute(
                sa.select(CrawlRun.started_at, CrawlRun.company_ids)
                .where(
                    CrawlRun.adapter == adapter.name,
                    CrawlRun.target == adapter.target,
                    CrawlRun.started_at < run_started_at,
                    # Only completed runs count. A crashed run proves nothing
                    # about whether a job disappeared.
                    CrawlRun.status.in_([CrawlStatus.SUCCESS, CrawlStatus.PARTIAL]),
                )
                .order_by(CrawlRun.started_at.desc())
                .limit(1)
            )
        ).one_or_none()

        if previous is None:
            # First completed run for this target: nothing has had a chance to
            # be missed twice.
            return

        previous_started_at, previous_company_ids = previous
        company_ids = set(self._company_cache.values()) | {
            int(value) for value in (previous_company_ids or [])
        }
        if not company_ids:
            return

        raw_result = await self._session.execute(
            sa.update(Job)
            .where(
                Job.company_id.in_(company_ids),
                Job.canonical_source == adapter.source,
                Job.status == JobStatus.ACTIVE,
                Job.last_seen_at < previous_started_at,
            )
            .values(status=JobStatus.EXPIRED, updated_at=sa.func.now())
        )
        result = cast("CursorResult[Any]", raw_result)
        outcome.jobs_expired += result.rowcount or 0
