"""Running adapters and recording what happened.

Every target gets its own ``crawl_runs`` row, so the Phase 4 health dashboard
can say "Greenhouse/razorpay last succeeded at 04:12 with 38 jobs" rather than
"greenhouse: probably fine".
"""

from __future__ import annotations

import asyncio
import datetime as dt
import time
from dataclasses import dataclass
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from hiringmap.config import Settings, get_settings
from hiringmap.enums import CrawlStatus, JobStatus
from hiringmap.ingest.classify.classifier import Classifier
from hiringmap.ingest.client import CrawlClient, CrawlError, QuotaExhaustedError
from hiringmap.ingest.geocode.geocoder import Geocoder, build_providers
from hiringmap.ingest.pipeline import IngestPipeline
from hiringmap.ingest.registry import AdapterSpec, targets_for
from hiringmap.ingest.types import IngestOutcome
from hiringmap.logging import get_logger
from hiringmap.models import CrawlRun, Job

log = get_logger(__name__)


@dataclass(slots=True)
class RunReport:
    adapter: str
    targets_attempted: int = 0
    targets_succeeded: int = 0
    targets_failed: int = 0
    #: Never attempted, because a metered source ran out of quota mid-run.
    targets_skipped: int = 0
    outcome: IngestOutcome | None = None
    duration_seconds: float = 0.0
    classifier: dict[str, object] | None = None
    geocoder: dict[str, int] | None = None
    unresolved_locations: list[tuple[str, int]] | None = None


async def run_target(
    session: AsyncSession,
    client: CrawlClient,
    spec: AdapterSpec,
    target: str,
    *,
    settings: Settings | None = None,
    geocoder: Geocoder | None = None,
    classifier: Classifier | None = None,
) -> IngestOutcome:
    """Crawl one board and write the results. Commits on completion."""
    settings = settings or get_settings()
    started_at = dt.datetime.now(dt.UTC)
    started_monotonic = time.monotonic()

    run = CrawlRun(
        adapter=spec.name, target=target, started_at=started_at, status=CrawlStatus.RUNNING
    )
    session.add(run)
    await session.flush()

    geocoder = geocoder or Geocoder(session, providers=build_providers(client, settings))
    classifier = classifier or Classifier(session)
    pipeline = IngestPipeline(session, geocoder, classifier, settings)
    adapter = spec.factory(client, target)

    try:
        outcome = await pipeline.ingest(adapter, run_started_at=started_at)
        status = CrawlStatus.PARTIAL if outcome.errors else CrawlStatus.SUCCESS
    except CrawlError as exc:
        outcome = IngestOutcome()
        outcome.record_error("discover", str(exc), target=target)
        status = CrawlStatus.FAILED
        log.warning("ingest.target_failed", adapter=spec.name, target=target, error=str(exc))

    run.finished_at = dt.datetime.now(dt.UTC)
    run.status = status
    run.jobs_found = outcome.jobs_found
    run.jobs_new = outcome.jobs_new
    run.jobs_updated = outcome.jobs_updated
    run.jobs_expired = outcome.jobs_expired
    run.errors = outcome.errors
    run.company_ids = outcome.company_ids
    await session.commit()

    log.info(
        "ingest.target_done",
        adapter=spec.name,
        target=target,
        status=status.value,
        found=outcome.jobs_found,
        new=outcome.jobs_new,
        updated=outcome.jobs_updated,
        skipped=outcome.jobs_skipped,
        expired=outcome.jobs_expired,
        duration=round(time.monotonic() - started_monotonic, 2),
    )
    return outcome


async def run_adapter(
    session_factory: async_sessionmaker[AsyncSession],
    client: CrawlClient,
    spec: AdapterSpec,
    *,
    targets: list[str] | None = None,
    settings: Settings | None = None,
    limit: int | None = None,
) -> RunReport:
    """Crawl every configured target for one adapter.

    Each target runs in its own session and transaction: one board returning
    nonsense must not roll back the twenty that already succeeded.
    """
    settings = settings or get_settings()
    board_tokens = targets if targets is not None else targets_for(spec.name)
    if limit is not None:
        board_tokens = board_tokens[:limit]

    report = RunReport(adapter=spec.name, outcome=IngestOutcome())
    assert report.outcome is not None
    started = time.monotonic()
    classifier_stats: dict[str, object] = {}
    geocoder_stats: dict[str, int] = {}
    unresolved: dict[str, int] = {}
    semaphore = asyncio.Semaphore(max(1, spec.concurrency))
    lock = asyncio.Lock()
    # Set when a metered source reports its allowance is gone. Every remaining
    # target would fail the same way, so they are skipped rather than run.
    out_of_quota = asyncio.Event()

    async def crawl(target: str) -> None:
        if out_of_quota.is_set():
            async with lock:
                report.targets_skipped += 1
            return
        async with semaphore, session_factory() as session:
            geocoder = Geocoder(session, providers=build_providers(client, settings))
            classifier = Classifier(session)
            try:
                outcome = await run_target(
                    session,
                    client,
                    spec,
                    target,
                    settings=settings,
                    geocoder=geocoder,
                    classifier=classifier,
                )
            except QuotaExhaustedError as exc:
                await session.rollback()
                out_of_quota.set()
                async with lock:
                    report.targets_failed += 1
                    report.outcome.record_error("quota", str(exc), target=target)  # type: ignore[union-attr]
                log.warning("ingest.quota_exhausted", adapter=spec.name, error=str(exc))
                return
            except Exception as exc:
                await session.rollback()
                async with lock:
                    report.targets_failed += 1
                    report.outcome.record_error("run", str(exc), target=target)  # type: ignore[union-attr]
                log.warning(
                    "ingest.target_crashed", adapter=spec.name, target=target, error=str(exc)
                )
                return

            async with lock:
                report.outcome.merge(outcome)  # type: ignore[union-attr]
                if outcome.errors:
                    report.targets_failed += 1
                else:
                    report.targets_succeeded += 1
                for key, value in classifier.stats.items():
                    classifier_stats[key] = int(classifier_stats.get(key, 0)) + value  # type: ignore[call-overload]
                for key, count in geocoder.stats.items():
                    geocoder_stats[key] = geocoder_stats.get(key, 0) + count
                for query, seen in geocoder.unresolved.items():
                    unresolved[query] = unresolved.get(query, 0) + seen

    report.targets_attempted = len(board_tokens)
    await asyncio.gather(*(crawl(target) for target in board_tokens))

    report.duration_seconds = round(time.monotonic() - started, 2)
    report.classifier = classifier_stats
    report.geocoder = geocoder_stats
    report.unresolved_locations = sorted(unresolved.items(), key=lambda kv: kv[1], reverse=True)[
        :25
    ]
    return report


async def expire_stale_jobs(session: AsyncSession, settings: Settings | None = None) -> int:
    """Hard TTL sweep, regardless of what any source claims.

    A board that keeps re-listing a two-month-old req does not get to keep it
    on our map.
    """
    settings = settings or get_settings()
    cutoff = dt.datetime.now(dt.UTC) - dt.timedelta(days=settings.job_hard_ttl_days)
    raw_result = await session.execute(
        sa.update(Job)
        .where(
            Job.status == JobStatus.ACTIVE,
            sa.func.coalesce(Job.posted_at, Job.first_seen_at) < cutoff,
        )
        .values(status=JobStatus.EXPIRED, updated_at=sa.func.now())
    )
    await session.commit()
    expired = cast("CursorResult[Any]", raw_result).rowcount or 0
    if expired:
        log.info("ingest.ttl_expired", count=expired, ttl_days=settings.job_hard_ttl_days)
    return expired
