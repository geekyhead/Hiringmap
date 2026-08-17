"""Ingestion CLI.

python -m hiringmap.ingest run --adapter greenhouse
python -m hiringmap.ingest run --adapter lever --target razorpay
python -m hiringmap.ingest stats
python -m hiringmap.ingest probe --adapter ashby --tokens candidates.txt
"""

from __future__ import annotations

import asyncio
import pathlib
from typing import Annotated

import sqlalchemy as sa
import typer

from hiringmap.config import get_settings
from hiringmap.db import create_engine, create_session_factory
from hiringmap.enums import GeocodeConfidence, JobStatus
from hiringmap.ingest.client import CrawlClient
from hiringmap.ingest.registry import ADAPTERS, UNAVAILABLE, get_adapter_spec, targets_for
from hiringmap.ingest.runner import expire_stale_jobs, run_adapter
from hiringmap.logging import configure_logging, get_logger
from hiringmap.models import Company, CompanyLocation, CrawlRun, Job

log = get_logger(__name__)
app = typer.Typer(add_completion=False, help="HiringMap ingestion")


@app.command("list-adapters")
def list_adapters() -> None:
    """Show every adapter, whether it is enabled, and how many targets it has."""
    settings = get_settings()
    typer.echo(f"{'adapter':<16}{'enabled':<10}{'priority':<10}targets")
    for name, spec in sorted(ADAPTERS.items()):
        enabled = "yes" if spec.is_enabled(settings) else "no"
        typer.echo(f"{name:<16}{enabled:<10}{spec.priority:<10}{len(targets_for(name))}")
    for name, reason in sorted(UNAVAILABLE.items()):
        typer.echo(f"{name:<16}{'-':<10}{'-':<10}{reason}")


@app.command("run")
def run(
    adapter: Annotated[str, typer.Option(help="Adapter name, e.g. greenhouse")],
    target: Annotated[
        list[str] | None, typer.Option(help="Board token. Repeatable. Defaults to boards.yaml.")
    ] = None,
    limit: Annotated[int | None, typer.Option(help="Only crawl the first N targets")] = None,
) -> None:
    """Crawl one adapter's boards and upsert everything found."""
    configure_logging()
    asyncio.run(_run(adapter, target, limit))


async def _run(adapter_name: str, targets: list[str] | None, limit: int | None) -> None:
    settings = get_settings()
    spec = get_adapter_spec(adapter_name)
    if not spec.is_enabled(settings):
        raise typer.BadParameter(
            f"adapter {adapter_name!r} is disabled. "
            f"Set ADAPTER_{adapter_name.upper()}_ENABLED=true to use it."
        )

    engine = create_engine(settings)
    session_factory = create_session_factory(engine)
    try:
        async with CrawlClient(settings) as client:
            report = await run_adapter(
                session_factory,
                client,
                spec,
                targets=targets or None,
                settings=settings,
                limit=limit,
            )
    finally:
        await engine.dispose()

    outcome = report.outcome
    assert outcome is not None
    typer.echo("")
    typer.echo(f"adapter            {report.adapter}")
    typer.echo(
        f"targets            {report.targets_succeeded} ok / "
        f"{report.targets_failed} failed / {report.targets_attempted} attempted"
    )
    typer.echo(f"jobs found         {outcome.jobs_found}")
    typer.echo(f"  new              {outcome.jobs_new}")
    typer.echo(f"  updated          {outcome.jobs_updated}")
    typer.echo(f"  skipped          {outcome.jobs_skipped}  (outside India or unplaceable)")
    typer.echo(f"  expired          {outcome.jobs_expired}")
    typer.echo(f"companies new      {outcome.companies_new}")
    typer.echo(f"locations new      {outcome.locations_new}")
    typer.echo(f"classifier         {report.classifier}")
    typer.echo(f"geocoder           {report.geocoder}")
    typer.echo(f"duration           {report.duration_seconds}s")
    if report.unresolved_locations:
        typer.echo("")
        typer.echo("top unresolved locations (candidates for gazetteer.yaml):")
        for query, count in report.unresolved_locations:
            typer.echo(f"  {count:>4}  {query}")


@app.command("stats")
def stats() -> None:
    """Live counts. This is what "Phase 1 is done" is measured against."""
    configure_logging()
    asyncio.run(_stats())


async def _stats() -> None:
    engine = create_engine()
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            active = Job.status == JobStatus.ACTIVE

            totals = (
                await session.execute(
                    sa.select(
                        sa.select(sa.func.count()).select_from(Company).scalar_subquery(),
                        sa.select(sa.func.count()).select_from(CompanyLocation).scalar_subquery(),
                        sa.select(sa.func.count()).select_from(Job).where(active).scalar_subquery(),
                        sa.select(sa.func.count())
                        .select_from(Job)
                        .where(Job.status == JobStatus.EXPIRED)
                        .scalar_subquery(),
                    )
                )
            ).one()
            companies, locations, active_jobs, expired_jobs = totals

            cities = (
                await session.execute(
                    sa.select(
                        CompanyLocation.city_normalized,
                        sa.func.count(sa.distinct(Company.id)).label("companies"),
                        sa.func.count(Job.id).label("jobs"),
                    )
                    .select_from(CompanyLocation)
                    .join(Company, Company.id == CompanyLocation.company_id)
                    .join(Job, sa.and_(Job.location_id == CompanyLocation.id, active))
                    .group_by(CompanyLocation.city_normalized)
                    .order_by(sa.desc("jobs"))
                )
            ).all()

            domains = (
                await session.execute(
                    sa.select(Job.domain, sa.func.count())
                    .where(active)
                    .group_by(Job.domain)
                    .order_by(sa.desc(sa.func.count()))
                )
            ).all()

            confidence = (
                await session.execute(
                    sa.select(CompanyLocation.geocode_confidence, sa.func.count())
                    .group_by(CompanyLocation.geocode_confidence)
                    .order_by(sa.desc(sa.func.count()))
                )
            ).all()

            runs = (
                await session.execute(
                    sa.select(
                        CrawlRun.adapter,
                        CrawlRun.status,
                        sa.func.count(),
                        sa.func.max(CrawlRun.started_at),
                    )
                    .group_by(CrawlRun.adapter, CrawlRun.status)
                    .order_by(CrawlRun.adapter)
                )
            ).all()
    finally:
        await engine.dispose()

    typer.echo(f"companies          {companies}")
    typer.echo(f"locations          {locations}")
    typer.echo(f"active jobs        {active_jobs}")
    typer.echo(f"expired jobs       {expired_jobs}")

    metros_over_50 = [row for row in cities if row.jobs >= 50]
    typer.echo("")
    typer.echo(f"cities with jobs   {len(cities)}  ({len(metros_over_50)} with 50+)")
    for row in cities[:15]:
        typer.echo(f"  {row.jobs:>6}  {row.companies:>4} cos  {row.city_normalized}")

    typer.echo("")
    typer.echo("domains")
    for domain, count in domains:
        typer.echo(f"  {count:>6}  {domain}")

    typer.echo("")
    typer.echo("geocode confidence")
    total_locations = sum(count for _, count in confidence) or 1
    for level, count in confidence:
        share = 100 * count / total_locations
        typer.echo(f"  {count:>6}  {share:5.1f}%  {level}")
    exact_or_locality = sum(
        count
        for level, count in confidence
        if level in (GeocodeConfidence.EXACT, GeocodeConfidence.LOCALITY)
    )
    typer.echo(f"  {100 * exact_or_locality / total_locations:5.1f}% better than city-level")

    typer.echo("")
    typer.echo("crawl runs")
    for adapter, status, count, last in runs:
        typer.echo(f"  {adapter:<14}{status:<10}{count:>5}   last {last:%Y-%m-%d %H:%M}")


@app.command("expire")
def expire() -> None:
    """Apply the hard TTL to anything still marked active."""
    configure_logging()
    asyncio.run(_expire())


async def _expire() -> None:
    engine = create_engine()
    session_factory = create_session_factory(engine)
    try:
        async with session_factory() as session:
            count = await expire_stale_jobs(session)
    finally:
        await engine.dispose()
    typer.echo(f"expired {count} jobs past the hard TTL")


@app.command("probe")
def probe(
    adapter: Annotated[str, typer.Option(help="Adapter to probe")],
    tokens: Annotated[pathlib.Path, typer.Option(help="File with one candidate token per line")],
    out: Annotated[pathlib.Path | None, typer.Option(help="Write valid tokens here")] = None,
    min_india_jobs: Annotated[int, typer.Option(help="Keep boards with at least this many")] = 1,
) -> None:
    """Check which candidate board tokens are real and hire in India.

    Cheap and read-only: one request per token, at the usual rate limit,
    against the same public endpoints the adapter uses.
    """
    configure_logging()
    asyncio.run(_probe(adapter, tokens, out, min_india_jobs))


async def _probe(
    adapter_name: str,
    tokens_path: pathlib.Path,
    out_path: pathlib.Path | None,
    min_india_jobs: int,
) -> None:
    from hiringmap.ingest.probe import probe_tokens

    candidates = [
        line.strip()
        for line in tokens_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    spec = get_adapter_spec(adapter_name)

    async with CrawlClient() as client:
        results = await probe_tokens(client, spec, candidates)

    keepers = [r for r in results if r.india_jobs >= min_india_jobs]
    typer.echo("")
    for result in sorted(results, key=lambda r: r.india_jobs, reverse=True):
        marker = "keep" if result.india_jobs >= min_india_jobs else "    "
        typer.echo(
            f"{marker}  {result.token:<32}{result.status:<12}"
            f"total={result.total_jobs:<5} india={result.india_jobs}"
        )
    typer.echo("")
    typer.echo(f"{len(keepers)}/{len(results)} boards hire in India")

    if out_path is not None:
        out_path.write_text("\n".join(r.token for r in keepers) + "\n", encoding="utf-8")
        typer.echo(f"wrote {len(keepers)} tokens to {out_path}")


@app.command("discover")
def discover(
    domains: Annotated[pathlib.Path, typer.Option(help="File with one company domain per line")],
    out: Annotated[
        pathlib.Path | None, typer.Option(help="Write a boards.yaml fragment here")
    ] = None,
    concurrency: Annotated[int, typer.Option(help="Domains to visit at once")] = 8,
) -> None:
    """Derive ATS board tokens from company careers pages.

    The opposite of `probe`: instead of guessing tokens against every vendor,
    ask each company where its jobs live and believe the answer. Domains are
    public knowledge; tokens are not.
    """
    configure_logging()
    asyncio.run(_discover(domains, out, concurrency))


async def _discover(
    domains_path: pathlib.Path, out_path: pathlib.Path | None, concurrency: int
) -> None:
    import yaml

    from hiringmap.ingest.discovery import BoardDiscovery, BoardMatch, merge_into_boards

    domains = [
        line.strip()
        for line in domains_path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]

    semaphore = asyncio.Semaphore(max(1, concurrency))
    found: list[BoardMatch] = []

    async with CrawlClient() as client:
        discovery = BoardDiscovery(client)

        async def visit(domain: str) -> None:
            async with semaphore:
                found.extend(await discovery.for_domain(domain))

        await asyncio.gather(*(visit(domain) for domain in domains))

    by_provider: dict[str, list[str]] = {}
    for match in found:
        by_provider.setdefault(match.provider, []).append(match.token)

    typer.echo("")
    for provider, tokens in sorted(by_provider.items()):
        typer.echo(f"{provider:<16}{len(set(tokens))} boards")
    typer.echo(
        f"\n{len({(m.provider, m.token) for m in found})} boards from {len(domains)} domains"
    )

    if out_path is not None:
        merged = merge_into_boards({}, found)
        out_path.write_text(yaml.safe_dump(merged, sort_keys=True), encoding="utf-8")
        typer.echo(f"wrote {out_path}")


@app.command("reslug")
def reslug_command(
    apply: Annotated[
        bool, typer.Option("--apply", help="Write the changes. Omit for a dry run.")
    ] = False,
) -> None:
    """Recompute company slugs and job fingerprints, merging what now collides.

    Run this after changing ``normalize_company``. Both values are derived once
    at write time, so existing rows keep the identity they were written with --
    including fingerprints, which is what stops the next crawl from matching
    them. See ``hiringmap.scripts.reslug``.
    """
    configure_logging()
    asyncio.run(_reslug(apply))


async def _reslug(apply: bool) -> None:
    from hiringmap.scripts.reslug import reslug

    factory = create_session_factory(create_engine())
    async with factory() as session:
        report = reslug_report = await reslug(session)
        if apply:
            await session.commit()
        else:
            await session.rollback()

    typer.echo("")
    typer.echo(f"companies merged      {report.companies_merged}")
    typer.echo(f"companies renamed     {report.companies_renamed}")
    typer.echo(f"locations merged      {report.locations_merged}")
    typer.echo(f"duplicate jobs merged {report.duplicate_jobs_merged}")
    typer.echo(f"fingerprints rewrite  {report.fingerprints_rewritten}")
    if reslug_report.clean:
        typer.echo("\nnothing to do -- every derived identity already matches the code")
    elif not apply:
        typer.echo("\ndry run -- rolled back. Re-run with --apply to write.")


@app.command("reclassify")
def reclassify_command(
    apply: Annotated[
        bool, typer.Option("--apply", help="Write the changes. Omit for a dry run.")
    ] = False,
) -> None:
    """Re-run the ruleset over jobs it could not place the first time.

    Run this after adding patterns to ``domain_rules.yaml``. Classification is
    cached at ingest, so a broader ruleset does nothing for rows already
    stored. Only jobs currently in ``other`` are touched -- see
    ``hiringmap.scripts.reclassify`` for why that restriction matters.
    """
    configure_logging()
    asyncio.run(_reclassify(apply))


async def _reclassify(apply: bool) -> None:
    from hiringmap.scripts.reclassify import reclassify

    factory = create_session_factory(create_engine())
    async with factory() as session:
        report = await reclassify(session)
        if apply:
            await session.commit()
        else:
            await session.rollback()

    typer.echo("")
    typer.echo(f"distinct unplaced titles  {report.considered}")
    typer.echo(f"jobs reclassified         {report.reclassified}")
    typer.echo(f"titles still unmatched    {report.still_unmatched}")
    for domain, count in report.by_domain.items():
        typer.echo(f"  {domain:<12} {count}")
    if report.clean:
        typer.echo("\nnothing to do -- the ruleset places nothing new")
    elif not apply:
        typer.echo("\ndry run -- rolled back. Re-run with --apply to write.")


if __name__ == "__main__":
    app()
