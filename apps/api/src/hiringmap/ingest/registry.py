"""Which adapters exist, whether they are switched on, and what to point them at.

Every Tier 3 source is behind a feature flag so one can be killed without a
deploy. Tier 4 sources appear here as unavailable, with a reason.
"""

from __future__ import annotations

import functools
import pathlib
from collections.abc import Callable
from dataclasses import dataclass

import yaml

from hiringmap.config import Settings, get_settings
from hiringmap.enums import SOURCE_PRIORITY, JobSource
from hiringmap.ingest.adapters.ashby import AshbyAdapter
from hiringmap.ingest.adapters.greenhouse import GreenhouseAdapter
from hiringmap.ingest.adapters.jsearch import JSearchAdapter
from hiringmap.ingest.adapters.jsonld_careers import JsonLdCareersAdapter
from hiringmap.ingest.adapters.lever import LeverAdapter
from hiringmap.ingest.adapters.personio import PersonioAdapter
from hiringmap.ingest.adapters.recruitee import RecruiteeAdapter
from hiringmap.ingest.adapters.workable import WorkableAdapter
from hiringmap.ingest.adapters.workday import WorkdayAdapter
from hiringmap.ingest.client import CrawlClient
from hiringmap.ingest.protocol import SourceAdapter

BOARDS_PATH = pathlib.Path(__file__).resolve().parent / "data" / "boards.yaml"

AdapterFactory = Callable[[CrawlClient, str], SourceAdapter]


@dataclass(frozen=True, slots=True)
class AdapterSpec:
    name: str
    source: JobSource
    factory: AdapterFactory
    #: Reads the feature flag off Settings.
    is_enabled: Callable[[Settings], bool]
    #: How many targets to crawl at once. Safe to raise only when targets sit
    #: on different hosts: the rate limiter serializes per host, so concurrency
    #: across one shared API host buys nothing and just queues.
    concurrency: int = 1

    @property
    def priority(self) -> int:
        return SOURCE_PRIORITY[self.source]


ADAPTERS: dict[str, AdapterSpec] = {
    "greenhouse": AdapterSpec(
        name="greenhouse",
        source=JobSource.GREENHOUSE,
        factory=GreenhouseAdapter,
        is_enabled=lambda s: s.adapter_greenhouse_enabled,
    ),
    "lever": AdapterSpec(
        name="lever",
        source=JobSource.LEVER,
        factory=LeverAdapter,
        is_enabled=lambda s: s.adapter_lever_enabled,
    ),
    "ashby": AdapterSpec(
        name="ashby",
        source=JobSource.ASHBY,
        factory=AshbyAdapter,
        is_enabled=lambda s: s.adapter_ashby_enabled,
    ),
    "workable": AdapterSpec(
        name="workable",
        source=JobSource.WORKABLE,
        factory=WorkableAdapter,
        is_enabled=lambda s: s.adapter_workable_enabled,
    ),
    "recruitee": AdapterSpec(
        name="recruitee",
        source=JobSource.RECRUITEE,
        factory=RecruiteeAdapter,
        # One subdomain per tenant, so these are separate hosts.
        is_enabled=lambda s: s.adapter_recruitee_enabled,
        concurrency=6,
    ),
    "personio": AdapterSpec(
        name="personio",
        source=JobSource.PERSONIO,
        factory=PersonioAdapter,
        is_enabled=lambda s: s.adapter_personio_enabled,
        concurrency=6,
    ),
    "workday": AdapterSpec(
        name="workday",
        source=JobSource.WORKDAY,
        factory=WorkdayAdapter,
        is_enabled=lambda s: s.adapter_workday_enabled,
        # Every tenant is its own host.
        concurrency=6,
    ),
    "jsearch": AdapterSpec(
        name="jsearch",
        source=JobSource.JSEARCH,
        factory=JSearchAdapter,
        is_enabled=lambda s: s.adapter_jsearch_enabled and bool(s.jsearch_api_key),
        # One host, but each request takes most of a minute. The limiter still
        # issues one request per second; concurrency only stops us idling
        # while the server assembles the previous one.
        concurrency=6,
    ),
    "jsonld_careers": AdapterSpec(
        name="jsonld_careers",
        source=JobSource.JSONLD_CAREERS,
        factory=JsonLdCareersAdapter,
        is_enabled=lambda s: s.adapter_jsonld_careers_enabled,
        # One company per host, so these genuinely parallelise.
        concurrency=8,
    ),
}

#: Sources that need a signed data partnership. Named here so `list-adapters`
#: tells the truth about why they are missing rather than staying silent.
UNAVAILABLE: dict[str, str] = {
    "naukri_partner": "requires a signed data partnership; no public API",
    "foundit_partner": "requires a signed data partnership; no public API",
    "linkedin_partner": "requires a signed data partnership; no public API",
    # Investigated 2026-08-13. Each reason is a measured result, not a guess.
    "smartrecruiters": (
        "robots.txt allows /v1/companies/ for LinkedInBot only and disallows "
        "everyone else; needs an allowlist agreement"
    ),
    "keka": "no public job API found; /careers redirects to a tenant portal",
    "darwinbox": "careers portal is an SPA shell with no public JSON endpoint",
    "zoho_recruit": "careers pages are server-rendered HTML; no JSON board API",
    "teamtailor": "public jobs.json feed carries no location, so nothing to place on a map",
    "freshteam": "product discontinued by Freshworks; endpoints 503 or robots-blocked",
}


def enabled_adapters(settings: Settings | None = None) -> list[AdapterSpec]:
    settings = settings or get_settings()
    return [spec for spec in ADAPTERS.values() if spec.is_enabled(settings)]


def get_adapter_spec(name: str) -> AdapterSpec:
    try:
        return ADAPTERS[name]
    except KeyError:
        known = ", ".join(sorted(ADAPTERS))
        if name in UNAVAILABLE:
            raise KeyError(f"adapter {name!r} is not implemented: {UNAVAILABLE[name]}") from None
        raise KeyError(f"unknown adapter {name!r}. Known adapters: {known}") from None


@functools.lru_cache(maxsize=1)
def load_boards(path: str | None = None) -> dict[str, list[str]]:
    """Board tokens per adapter, from ``data/boards.yaml``.

    Duplicates are dropped and order is preserved, so the file stays readable
    when someone appends to it by hand.
    """
    source = pathlib.Path(path) if path else BOARDS_PATH
    if not source.exists():
        return {}
    data = yaml.safe_load(source.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{source}: expected a mapping of adapter -> list of tokens")

    boards: dict[str, list[str]] = {}
    for adapter, tokens in data.items():
        if tokens is None:
            boards[str(adapter)] = []
            continue
        if not isinstance(tokens, list):
            raise ValueError(f"{source}: '{adapter}' must be a list of tokens")
        seen: set[str] = set()
        ordered: list[str] = []
        for token in tokens:
            if not isinstance(token, str):
                raise ValueError(f"{source}: '{adapter}' contains a non-string token {token!r}")
            cleaned = token.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                ordered.append(cleaned)
        boards[str(adapter)] = ordered
    return boards


def targets_for(adapter_name: str, path: str | None = None) -> list[str]:
    return load_boards(path).get(adapter_name, [])
