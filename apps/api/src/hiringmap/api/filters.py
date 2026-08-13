"""Query filters, shared by every endpoint that returns jobs.

The map and the list must agree on what "engineering roles posted in the last
week" means, so the predicate is built once here and reused. It also gives the
Redis cache key something stable to hash.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import Depends, Query
from sqlalchemy.sql.elements import ColumnElement

from hiringmap.config import get_settings
from hiringmap.enums import CompanySizeBucket, Domain, JobStatus, WorkMode
from hiringmap.models import Company, Job

#: Experience bands the UI offers, as (min_years, max_years) in job terms.
#: A job matches a band when its range overlaps the band at all -- a 3-7 year
#: role belongs in both "2-5" and "5-8", which is what a candidate expects.
EXPERIENCE_BANDS: dict[str, tuple[int, int | None]] = {
    "0-2": (0, 2),
    "2-5": (2, 5),
    "5-8": (5, 8),
    "8-12": (8, 12),
    "12+": (12, None),
}

ExperienceBand = Literal["0-2", "2-5", "5-8", "8-12", "12+"]


@dataclass(frozen=True, slots=True)
class JobFilters:
    domain: tuple[Domain, ...] = ()
    work_mode: tuple[WorkMode, ...] = ()
    experience_band: str | None = None
    posted_within_days: int | None = None
    company_size: tuple[CompanySizeBucket, ...] = ()
    has_salary: bool = False
    q: str | None = None
    #: Include jobs whose pin is only accurate to the city. On by default; the
    #: UI badges them rather than hiding them.
    include_approximate: bool = True
    _conditions: tuple[ColumnElement[bool], ...] = field(default=(), compare=False, repr=False)

    def conditions(self) -> list[ColumnElement[bool]]:
        """SQL predicates over `jobs`, joined to `companies` where needed."""
        clauses: list[ColumnElement[bool]] = [Job.status == JobStatus.ACTIVE]

        if self.domain:
            clauses.append(Job.domain.in_(self.domain))
        if self.work_mode:
            clauses.append(Job.work_mode.in_(self.work_mode))
        if self.company_size:
            clauses.append(Company.size_bucket.in_(self.company_size))
        if self.has_salary:
            clauses.append(sa.or_(Job.salary_min.is_not(None), Job.salary_max.is_not(None)))

        if self.experience_band is not None:
            band = EXPERIENCE_BANDS.get(self.experience_band)
            if band is not None:
                low, high = band
                # Overlap, not containment: a 3-7 year role belongs in both
                # "2-5" and "5-8", which is what a candidate expects.
                overlap = sa.or_(
                    Job.experience_max_years.is_(None), Job.experience_max_years >= low
                )
                if high is not None:
                    overlap = sa.and_(
                        overlap,
                        sa.or_(
                            Job.experience_min_years.is_(None),
                            Job.experience_min_years <= high,
                        ),
                    )
                # Jobs that stated no band at all still show. Hiding every
                # posting that forgot to say would gut the list.
                unstated = sa.and_(
                    Job.experience_min_years.is_(None), Job.experience_max_years.is_(None)
                )
                clauses.append(sa.or_(unstated, overlap))

        days = self.posted_within_days
        if days is None:
            days = get_settings().job_default_max_age_days
        if days > 0:
            cutoff = sa.func.now() - sa.text(f"interval '{int(days)} days'")
            # A job with no posted_at falls back to when we first saw it.
            clauses.append(sa.func.coalesce(Job.posted_at, Job.first_seen_at) >= cutoff)

        if self.q:
            pattern = f"%{self.q.strip()}%"
            clauses.append(sa.or_(Job.title.ilike(pattern), Company.name.ilike(pattern)))

        return clauses

    def cache_key(self) -> str:
        """Stable hash of the filter set, for the Redis key."""
        parts = [
            ",".join(sorted(d.value for d in self.domain)),
            ",".join(sorted(w.value for w in self.work_mode)),
            self.experience_band or "",
            str(self.posted_within_days if self.posted_within_days is not None else ""),
            ",".join(sorted(s.value for s in self.company_size)),
            "1" if self.has_salary else "0",
            (self.q or "").strip().lower(),
            "1" if self.include_approximate else "0",
        ]
        return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]

    @property
    def is_default(self) -> bool:
        return self.cache_key() == JobFilters().cache_key()


def job_filters(
    domain: Annotated[list[Domain] | None, Query(description="Job families")] = None,
    work_mode: Annotated[list[WorkMode] | None, Query()] = None,
    experience_band: Annotated[ExperienceBand | None, Query()] = None,
    posted_within_days: Annotated[int | None, Query(ge=0, le=365)] = None,
    company_size: Annotated[list[CompanySizeBucket] | None, Query()] = None,
    has_salary: Annotated[bool, Query()] = False,
    q: Annotated[str | None, Query(max_length=120, description="Company or title search")] = None,
    include_approximate: Annotated[bool, Query()] = True,
) -> JobFilters:
    return JobFilters(
        domain=tuple(domain or ()),
        work_mode=tuple(work_mode or ()),
        experience_band=experience_band,
        posted_within_days=posted_within_days,
        company_size=tuple(company_size or ()),
        has_salary=has_salary,
        q=q.strip() if q and q.strip() else None,
        include_approximate=include_approximate,
    )


FilterDep = Annotated[JobFilters, Depends(job_filters)]
