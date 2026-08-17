"""Re-run the ruleset over jobs it could not place the first time.

``domain_rules.yaml`` is meant to grow: the classifier logs every title nothing
matched so the frequent ones can be promoted into rules. But classification
happens once, at ingest, and the result is cached -- so growing the ruleset
does nothing for the rows already stored. This applies the new rules to them.

**Only jobs currently in ``other`` are touched.** Two reasons, and the second
is not obvious:

1. A job already placed was placed for a reason, and re-deriving everything
   would let a broadened pattern silently steal rows from a narrower one.
2. More importantly, not every stored domain came from the title. When no rule
   matches, ``Classifier`` falls back to running the *department* string
   through the same rules at confidence 0.6 -- and for aggregator rows the
   department is the publisher. Roughly 165 jobs are classified that way.
   Re-deriving from the title alone would quietly demote every one of them
   back to ``other``.

Titles that fall through are deliberately not cached by ``Classifier``, so the
rows this fixes have no ``title_classifications`` entry to invalidate. The
cache is written here as the rules now decide, which is what stops the next
crawl re-deciding them the old way.

Idempotent: a second run reports nothing to do.
"""

from __future__ import annotations

import collections
from dataclasses import dataclass, field
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy import CursorResult
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.enums import ClassificationMethod, Domain, JobStatus
from hiringmap.ingest.classify.rules import RuleSet, get_rules
from hiringmap.logging import get_logger
from hiringmap.models import Job, TitleClassification

log = get_logger(__name__)


@dataclass(slots=True)
class ReclassifyReport:
    considered: int = 0
    reclassified: int = 0
    still_unmatched: int = 0
    by_domain: dict[str, int] = field(default_factory=dict)

    @property
    def clean(self) -> bool:
        return self.reclassified == 0


async def reclassify(session: AsyncSession, *, rules: RuleSet | None = None) -> ReclassifyReport:
    """Apply the current ruleset to every job still sitting in ``other``."""
    ruleset = rules or get_rules()
    report = ReclassifyReport()

    rows = (
        await session.execute(
            sa.select(Job.title_normalized)
            .where(Job.domain == Domain.OTHER, Job.status == JobStatus.ACTIVE)
            .distinct()
        )
    ).all()
    report.considered = len(rows)

    placed: dict[str, tuple[Domain, str | None]] = {}
    for (title,) in rows:
        if not title:
            continue
        match = ruleset.classify(title)
        if match is None:
            report.still_unmatched += 1
            continue
        placed[title] = (match.domain, match.sub_domain)

    if not placed:
        return report

    counts: collections.Counter[str] = collections.Counter()
    for title, (domain, sub_domain) in placed.items():
        raw_result = await session.execute(
            sa.update(Job)
            .where(
                Job.title_normalized == title,
                Job.domain == Domain.OTHER,
                Job.status == JobStatus.ACTIVE,
            )
            .values(domain=domain, sub_domain=sub_domain, updated_at=sa.func.now())
        )
        moved = cast("CursorResult[Any]", raw_result).rowcount or 0
        report.reclassified += moved
        counts[domain.value] += moved

        # Write the cache the pipeline will read on the next crawl, so this
        # title is not re-decided the old way.
        await session.execute(
            insert(TitleClassification)
            .values(
                title_normalized=title,
                domain=domain,
                sub_domain=sub_domain,
                method=ClassificationMethod.RULE,
                confidence=1.0,
            )
            .on_conflict_do_update(
                index_elements=[TitleClassification.title_normalized],
                set_={
                    "domain": domain,
                    "sub_domain": sub_domain,
                    "method": ClassificationMethod.RULE,
                    "confidence": 1.0,
                },
            )
        )

    report.by_domain = dict(counts.most_common())
    log.info("reclassify.done", moved=report.reclassified, by_domain=report.by_domain)
    return report
