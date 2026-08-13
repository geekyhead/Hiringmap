"""Enum values must agree across Python, PostgreSQL and TypeScript.

Alembic does not diff enum members, and nothing type-checks across the
language boundary, so these three copies can silently drift. They do not,
because of this file.
"""

from __future__ import annotations

import pathlib
import re
from enum import StrEnum

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from hiringmap.enums import (
    PG_ENUMS,
    SOURCE_PRIORITY,
    ClassificationMethod,
    CompanySizeBucket,
    CrawlStatus,
    Domain,
    EmploymentType,
    GeocodeConfidence,
    JobSource,
    JobStatus,
    SalaryPeriod,
    WorkMode,
)
from hiringmap.models.base import pg_enum_name

SHARED_TYPES_ENUMS = (
    pathlib.Path(__file__).resolve().parents[3] / "packages/shared-types/src/enums.ts"
)

#: TypeScript const name -> Python enum.
TS_TO_PY: dict[str, type[StrEnum]] = {
    "JOB_DOMAINS": Domain,
    "WORK_MODES": WorkMode,
    "JOB_STATUSES": JobStatus,
    "JOB_SOURCES": JobSource,
    "GEOCODE_CONFIDENCES": GeocodeConfidence,
    "COMPANY_SIZE_BUCKETS": CompanySizeBucket,
    "EMPLOYMENT_TYPES": EmploymentType,
    "SALARY_PERIODS": SalaryPeriod,
    "CRAWL_STATUSES": CrawlStatus,
    "CLASSIFICATION_METHODS": ClassificationMethod,
}

_TS_CONST = re.compile(
    r"export const (?P<name>[A-Z_]+)\s*=\s*\[(?P<body>.*?)\]\s*as const;",
    re.DOTALL,
)


def _parse_typescript_enums() -> dict[str, list[str]]:
    source = SHARED_TYPES_ENUMS.read_text(encoding="utf-8")
    return {
        match.group("name"): re.findall(r'"([^"]+)"', match.group("body"))
        for match in _TS_CONST.finditer(source)
    }


@pytest.mark.parametrize("enum_cls", PG_ENUMS, ids=lambda e: e.__name__)
async def test_python_enum_matches_database(enum_cls: type[StrEnum], engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        rows = await conn.execute(
            sa.text(
                "SELECT e.enumlabel FROM pg_enum e "
                "JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = :name ORDER BY e.enumsortorder"
            ),
            {"name": pg_enum_name(enum_cls)},
        )
        database_labels = [row[0] for row in rows]

    assert database_labels == [member.value for member in enum_cls], (
        f"{enum_cls.__name__} differs from PostgreSQL type "
        f"'{pg_enum_name(enum_cls)}'. Write a migration with "
        "ALTER TYPE ... ADD VALUE."
    )


def test_typescript_enums_match_python() -> None:
    typescript = _parse_typescript_enums()
    missing = set(TS_TO_PY) - set(typescript)
    assert not missing, f"missing from enums.ts: {sorted(missing)}"

    for ts_name, enum_cls in TS_TO_PY.items():
        assert typescript[ts_name] == [member.value for member in enum_cls], (
            f"{ts_name} in packages/shared-types/src/enums.ts does not match "
            f"{enum_cls.__name__} in hiringmap/enums.py"
        )


def test_every_pg_enum_is_shared_with_typescript() -> None:
    """A new backend enum should not quietly skip the frontend."""
    shared = {enum_cls.__name__ for enum_cls in TS_TO_PY.values()}
    backend = {enum_cls.__name__ for enum_cls in PG_ENUMS}
    assert backend == shared


def test_every_source_has_a_priority() -> None:
    assert set(SOURCE_PRIORITY) == set(JobSource)


def test_company_careers_outranks_every_other_source() -> None:
    """The dedup rule from the brief: company careers page beats an ATS board,
    which beats an aggregator."""
    company = SOURCE_PRIORITY[JobSource.COMPANY_CAREERS]
    ats = SOURCE_PRIORITY[JobSource.GREENHOUSE]
    aggregator = SOURCE_PRIORITY[JobSource.ADZUNA]
    assert company < ats < aggregator
    assert all(
        company <= priority
        for source, priority in SOURCE_PRIORITY.items()
        if source is not JobSource.COMPANY_CAREERS
    )
