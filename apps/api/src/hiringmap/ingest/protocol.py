"""The adapter contract.

Everything that produces jobs implements this and nothing more. A licensed
partner feed drops in later by satisfying the same three attributes and one
method, with no changes anywhere else in the pipeline.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

from hiringmap.enums import JobSource
from hiringmap.ingest.types import RawJob


@runtime_checkable
class SourceAdapter(Protocol):
    """One adapter instance covers one target: a board token, or a company.

    ``discover`` is declared with a plain ``def`` returning ``AsyncIterator``
    rather than ``async def``. Calling an async generator function returns the
    generator immediately, not a coroutine, so the plain form is what
    implementations actually satisfy under mypy strict.
    """

    #: Stable identifier used in logs and crawl_runs.adapter.
    name: str
    #: Which enum member ends up on jobs.canonical_source.
    source: JobSource
    #: Lower wins during dedup. Mirrors SOURCE_PRIORITY.
    priority: int
    #: Board token, company slug, or whatever this adapter is pointed at.
    target: str

    def discover(self) -> AsyncIterator[RawJob]: ...
