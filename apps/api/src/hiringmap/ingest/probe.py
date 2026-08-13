"""Board discovery: which candidate tokens are real, and which hire in India.

Compiling the target list is the actual hard part of Tier 1 -- the adapters are
easy, knowing which boards to point them at is not. This runs each candidate
through its own adapter (so it exercises the real parsing path) and counts how
many postings land in an Indian city.

Read-only, one pass, at the standard rate limit.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.geocode.gazetteer import get_gazetteer
from hiringmap.ingest.registry import AdapterSpec
from hiringmap.logging import get_logger

log = get_logger(__name__)


@dataclass(slots=True)
class ProbeResult:
    token: str
    status: str
    total_jobs: int = 0
    india_jobs: int = 0
    company_name: str | None = None
    error: str | None = None


async def probe_token(client: CrawlClient, spec: AdapterSpec, token: str) -> ProbeResult:
    gazetteer = get_gazetteer()
    adapter = spec.factory(client, token)
    total = 0
    india = 0
    company_name: str | None = None

    try:
        async for raw in adapter.discover():
            total += 1
            company_name = company_name or raw.company.name
            for location in raw.locations:
                if location.country is not None and location.country != "IN":
                    continue
                hit = gazetteer.resolve(
                    city=location.city, locality=location.locality, raw=location.raw
                )
                if hit is not None:
                    india += 1
                    break
    except CrawlError as exc:
        return ProbeResult(token, "unreachable", total, india, company_name, str(exc)[:120])
    except Exception as exc:
        return ProbeResult(token, "error", total, india, company_name, str(exc)[:120])

    if total == 0:
        return ProbeResult(token, "empty", 0, 0, company_name)
    return ProbeResult(token, "ok", total, india, company_name)


async def probe_tokens(
    client: CrawlClient,
    spec: AdapterSpec,
    tokens: list[str],
    *,
    concurrency: int | None = None,
) -> list[ProbeResult]:
    """Probe many tokens.

    Concurrency is safe here despite the rate limit: these boards live on one
    host, and the limiter serializes per host regardless of how many coroutines
    are queued. The concurrency just keeps the pipe full while one request
    waits.
    """
    semaphore = asyncio.Semaphore(concurrency or max(4, spec.concurrency))

    async def guarded(token: str) -> ProbeResult:
        async with semaphore:
            result = await probe_token(client, spec, token)
            log.info(
                "probe.result",
                adapter=spec.name,
                token=token,
                status=result.status,
                total=result.total_jobs,
                india=result.india_jobs,
            )
            return result

    return list(await asyncio.gather(*(guarded(token) for token in tokens)))
