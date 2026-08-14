"""Re-derive company slugs and job fingerprints, merging what now collides.

Both are derived values, and both are computed once at write time. When
:func:`normalize_company` changes, every row already in the database keeps the
identity it was written with -- so "Hitachi Careers" stays a separate company
from "Hitachi", and worse, its jobs keep fingerprints computed the old way, so
the next crawl matches nothing and inserts the lot a second time.

Crawling again would eventually converge the company rows, but it costs API
credits and does nothing for the fingerprints. This recomputes both in place.

Order matters, because the schema will otherwise quietly destroy data:

1. **Companies merge before the loser row is deleted.** ``jobs.company_id``
   is ``ON DELETE CASCADE``; drop the company first and its jobs go with it.
2. **Locations merge before the duplicate is deleted.** ``jobs.location_id``
   is ``ON DELETE SET NULL``; drop the location first and its jobs silently
   become unpinned rather than moving to the surviving location.
3. **Fingerprints are recomputed last**, once company names are final.

Unique columns are staged through a temporary value. A survivor's new
fingerprint can equal a *different* survivor's current one partway through the
update, and ``uq_jobs_fingerprint`` does not care that the clash is transient.

Recomputation collides exactly where two rows always described one opening.
Those merge, keeping the better-sourced row -- lower ``SOURCE_PRIORITY`` wins,
matching ``IngestPipeline._upsert_job``.

Idempotent: a second run reports nothing to do.
"""

from __future__ import annotations

import collections
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.enums import SOURCE_PRIORITY, JobSource
from hiringmap.fingerprint import (
    _DOMAIN_SUFFIX,
    _PORTAL_SUFFIXES,
    job_fingerprint,
    slugify,
)
from hiringmap.logging import get_logger

log = get_logger(__name__)


@dataclass(slots=True)
class ReslugReport:
    companies_merged: int = 0
    companies_renamed: int = 0
    locations_merged: int = 0
    duplicate_jobs_merged: int = 0
    fingerprints_rewritten: int = 0

    @property
    def clean(self) -> bool:
        return not any(
            (
                self.companies_merged,
                self.companies_renamed,
                self.locations_merged,
                self.duplicate_jobs_merged,
                self.fingerprints_rewritten,
            )
        )


def display_name_rank(name: str) -> tuple[int, int, str]:
    """Sort key picking the employer's name over its careers portal's.

    Length alone gets this wrong: "Hilti Careers" is shorter than "Hilti
    Corporation" but names a job board rather than a company. So a trailing
    portal word is penalised first, a domain ending second, and only then is
    the shorter name preferred. The name itself breaks ties, so the choice does
    not depend on row order.
    """
    lowered = name.strip().lower()
    penalty = 0
    if any(lowered.endswith(" " + suffix) for suffix in _PORTAL_SUFFIXES):
        penalty += 2
    if _DOMAIN_SUFFIX.search(lowered):
        penalty += 1
    return (penalty, len(name), name)


async def reslug(session: AsyncSession) -> ReslugReport:
    """Bring every derived identity in the database up to date with the code."""
    report = ReslugReport()

    companies = (
        await session.execute(
            sa.text(
                "SELECT c.id, c.slug, c.name, count(j.id) AS jobs "
                "FROM companies c LEFT JOIN jobs j ON j.company_id = c.id "
                "GROUP BY 1, 2, 3"
            )
        )
    ).all()

    groups: dict[str, list[sa.Row[Any]]] = collections.defaultdict(list)
    for row in companies:
        groups[slugify(row.name)].append(row)

    for target, members in groups.items():
        # The row with the most jobs survives, so the fewest rows have to move.
        survivor = sorted(members, key=lambda r: (-r.jobs, r.id))[0]
        best_name = sorted((r.name for r in members), key=display_name_rank)[0]
        losers = [r for r in members if r.id != survivor.id]

        for loser in losers:
            report.locations_merged += await _absorb_locations(session, loser.id, survivor.id)
            await session.execute(
                sa.text("UPDATE jobs SET company_id = :new WHERE company_id = :old"),
                {"new": survivor.id, "old": loser.id},
            )
            await session.execute(sa.text("DELETE FROM companies WHERE id = :id"), {"id": loser.id})
            report.companies_merged += 1

        if survivor.slug != target or survivor.name != best_name:
            if not losers:
                report.companies_renamed += 1
            await session.execute(
                sa.text("UPDATE companies SET slug = :tmp, name = :name WHERE id = :id"),
                {"tmp": f"__tmp_{survivor.id}", "name": best_name, "id": survivor.id},
            )
            await session.execute(
                sa.text("UPDATE companies SET slug = :slug WHERE id = :id"),
                {"slug": target, "id": survivor.id},
            )

    await session.flush()
    await _rewrite_fingerprints(session, report)
    return report


async def _absorb_locations(session: AsyncSession, loser_id: int, survivor_id: int) -> int:
    """Move one company's locations onto another, folding duplicate labels.

    ``(company_id, label)`` is unique, so a label the survivor already has
    cannot simply be re-parented. Its jobs are repointed at the survivor's row
    first -- ``jobs.location_id`` is ``ON DELETE SET NULL``, so deleting before
    repointing would unpin them from the map instead.
    """
    merged = 0
    locations = (
        await session.execute(
            sa.text("SELECT id, label FROM company_locations WHERE company_id = :c"),
            {"c": loser_id},
        )
    ).all()
    for location in locations:
        existing = (
            await session.execute(
                sa.text("SELECT id FROM company_locations WHERE company_id = :c AND label = :l"),
                {"c": survivor_id, "l": location.label},
            )
        ).scalar()
        if existing is None:
            await session.execute(
                sa.text("UPDATE company_locations SET company_id = :c WHERE id = :id"),
                {"c": survivor_id, "id": location.id},
            )
            continue
        await session.execute(
            sa.text("UPDATE jobs SET location_id = :keep WHERE location_id = :drop"),
            {"keep": existing, "drop": location.id},
        )
        await session.execute(
            sa.text("DELETE FROM company_locations WHERE id = :id"), {"id": location.id}
        )
        merged += 1
    return merged


async def _rewrite_fingerprints(session: AsyncSession, report: ReslugReport) -> None:
    jobs = (
        await session.execute(
            sa.text(
                "SELECT j.id, j.fingerprint, j.title, j.canonical_source::text AS src, "
                "       c.name AS company, cl.city AS city "
                "FROM jobs j JOIN companies c ON c.id = j.company_id "
                "LEFT JOIN company_locations cl ON cl.id = j.location_id"
            )
        )
    ).all()

    wanted: dict[str, list[sa.Row[Any]]] = collections.defaultdict(list)
    for job in jobs:
        wanted[job_fingerprint(job.company, job.title, job.city)].append(job)

    for fingerprint, rows in wanted.items():
        if len(rows) > 1:
            keep = sorted(rows, key=lambda r: (SOURCE_PRIORITY[JobSource(r.src)], r.id))[0]
            for row in rows:
                if row.id == keep.id:
                    continue
                await _fold_job(session, keep.id, row.id)
                report.duplicate_jobs_merged += 1
            wanted[fingerprint] = [keep]

        row = wanted[fingerprint][0]
        if row.fingerprint != fingerprint:
            await session.execute(
                sa.text("UPDATE jobs SET fingerprint = :tmp WHERE id = :id"),
                {"tmp": f"tmp:{row.id}", "id": row.id},
            )
            report.fingerprints_rewritten += 1

    await session.flush()
    for fingerprint, rows in wanted.items():
        await session.execute(
            sa.text("UPDATE jobs SET fingerprint = :f WHERE id = :id AND fingerprint <> :f"),
            {"f": fingerprint, "id": rows[0].id},
        )


async def _fold_job(session: AsyncSession, keep_id: int, drop_id: int) -> None:
    """Merge one duplicate job into another and delete it.

    Provenance and click history follow the survivor. ``job_sources`` is unique
    on (job, source, source_job_id), so a row the survivor already has is left
    behind to be deleted with its parent rather than colliding on the move.
    """
    await session.execute(
        sa.text(
            "UPDATE job_sources SET job_id = :keep WHERE job_id = :drop "
            "AND NOT EXISTS ("
            "  SELECT 1 FROM job_sources existing "
            "  WHERE existing.job_id = :keep AND existing.source = job_sources.source "
            "  AND COALESCE(existing.source_job_id, '') "
            "      = COALESCE(job_sources.source_job_id, ''))"
        ),
        {"keep": keep_id, "drop": drop_id},
    )
    await session.execute(
        sa.text("UPDATE apply_clicks SET job_id = :keep WHERE job_id = :drop"),
        {"keep": keep_id, "drop": drop_id},
    )
    await session.execute(sa.text("DELETE FROM jobs WHERE id = :id"), {"id": drop_id})
