"""Rate limiting, robots parsing, snippet capping, experience extraction,
and the adapter registry."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest
import respx

from hiringmap.ingest.extract import parse_experience
from hiringmap.ingest.html import html_to_text, to_snippet
from hiringmap.ingest.ratelimit import HostRateLimiter
from hiringmap.ingest.registry import ADAPTERS, UNAVAILABLE, get_adapter_spec, load_boards
from hiringmap.ingest.robots import RobotsCache, host_of, origin_of
from tests.ingest.conftest import RobotsControl

# ------------------------------------------------------------- rate limiting


async def test_limiter_spaces_requests_to_one_host() -> None:
    limiter = HostRateLimiter(default_rate_per_sec=20.0)  # 50ms apart
    started = time.monotonic()
    for _ in range(3):
        await limiter.acquire("example.test")
    elapsed = time.monotonic() - started
    assert elapsed >= 0.09, "three requests must be spaced by at least two intervals"


async def test_limiter_does_not_make_hosts_wait_for_each_other() -> None:
    """Twenty boards at 1 req/s each is polite. One board at 20 req/s is not."""
    limiter = HostRateLimiter(default_rate_per_sec=20.0)
    started = time.monotonic()
    await asyncio.gather(
        limiter.acquire("a.test"), limiter.acquire("b.test"), limiter.acquire("c.test")
    )
    assert time.monotonic() - started < 0.05


async def test_a_crawl_delay_can_only_slow_a_host_down() -> None:
    limiter = HostRateLimiter(default_rate_per_sec=1.0)
    limiter.set_host_interval("fast.test", 0.01)
    bucket = await limiter._bucket_for("fast.test")
    assert bucket.interval == 1.0, "a site cannot ask us to go faster than our own limit"

    limiter.set_host_interval("slow.test", 10.0)
    slow = await limiter._bucket_for("slow.test")
    assert slow.interval == 10.0


def test_limiter_rejects_a_nonsense_rate() -> None:
    with pytest.raises(ValueError, match="must be positive"):
        HostRateLimiter(default_rate_per_sec=0)


# -------------------------------------------------------------------- robots


def test_origin_and_host_parsing() -> None:
    assert origin_of("https://example.test/a/b?c=1") == "https://example.test"
    assert host_of("https://Example.TEST/a") == "example.test"


def test_relative_urls_are_rejected() -> None:
    with pytest.raises(ValueError, match="not an absolute URL"):
        origin_of("/jobs")


async def test_robots_cache_reads_crawl_delay(
    mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    robots.set("delayed.test", "User-agent: *\nAllow: /\nCrawl-delay: 3\n")
    async with httpx.AsyncClient() as http:
        cache = RobotsCache(http, "TestBot/1.0")
        rules = await cache.rules_for("https://delayed.test/jobs")
    assert rules.crawl_delay == 3.0
    assert not rules.assumed_allow


async def test_a_server_error_on_robots_is_assumed_allow(
    mock_http: respx.MockRouter, robots: RobotsControl
) -> None:
    robots.set_status("broken.test", 500)
    async with httpx.AsyncClient() as http:
        rules = await RobotsCache(http, "TestBot/1.0").rules_for("https://broken.test/x")
    assert rules.assumed_allow
    assert rules.allows("https://broken.test/x", "TestBot/1.0")


# ------------------------------------------------------------------ snippets


def test_html_is_stripped() -> None:
    assert html_to_text("<p>Hello <b>world</b></p>") == "Hello world"


def test_double_encoded_html_is_unescaped_first() -> None:
    """Greenhouse escapes its already-HTML content field."""
    assert html_to_text("&lt;p&gt;Hello&lt;/p&gt;") == "Hello"


def test_empty_input_yields_nothing() -> None:
    assert html_to_text("") is None
    assert html_to_text(None) is None
    assert html_to_text("   ") is None
    assert to_snippet("<p>  </p>") is None


def test_snippet_never_exceeds_the_column() -> None:
    """The 500-character cap is a promise about not republishing JDs."""
    snippet = to_snippet("word " * 400)
    assert snippet is not None
    assert len(snippet) <= 500


def test_snippet_truncates_on_a_word_boundary() -> None:
    snippet = to_snippet("alpha bravo charlie " * 60)
    assert snippet is not None
    assert snippet.endswith("…")
    assert "  " not in snippet


def test_snippet_drops_boilerplate_openings() -> None:
    assert to_snippet("<p>About us: we make software.</p>") == "we make software."


def test_a_short_snippet_is_left_alone() -> None:
    assert to_snippet("<p>Build payment systems.</p>") == "Build payment systems."


# ---------------------------------------------------------------- experience


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("3-5 years of experience", (3, 5)),
        ("3 to 5 years", (3, 5)),
        ("3–5 yrs", (3, 5)),
        ("5+ years of experience", (5, None)),
        ("minimum 8 years", (8, None)),
        ("at least 2 years", (2, None)),
        ("7 years of experience", (7, None)),
        ("This is an internship", (0, 1)),
        ("Freshers welcome", (0, 1)),
    ],
)
def test_experience_is_recovered(text: str, expected: tuple[int | None, int | None]) -> None:
    assert parse_experience(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "We are a team of 200 people",
        "Founded in 1998",
        "Salary up to 40 lakhs",
        "",
        "No numbers here at all",
    ],
)
def test_experience_is_not_invented(text: str) -> None:
    """A wrong band is worse than an empty one -- it silently breaks filtering."""
    assert parse_experience(text) == (None, None)


def test_absurd_year_counts_are_rejected() -> None:
    assert parse_experience("99 years of experience") == (None, None)


def test_title_is_checked_before_description() -> None:
    assert parse_experience("Engineer (3-5 years)", "we want 10+ years") == (3, 5)


# ------------------------------------------------------------------ registry


def test_every_built_adapter_is_registered() -> None:
    assert set(ADAPTERS) == {
        "greenhouse",
        "lever",
        "ashby",
        "workable",
        "recruitee",
        "personio",
        "workday",
        "jsearch",
        "jsonld_careers",
    }


def test_only_multi_host_adapters_run_concurrently() -> None:
    """Concurrency across targets that share one API host buys nothing -- the
    rate limiter serializes per host either way. It only helps when each target
    is its own site, which is the JSON-LD case."""
    # One host per tenant: these parallelise.
    for name in ("jsonld_careers", "recruitee", "personio"):
        assert ADAPTERS[name].concurrency > 1
    # One shared API host: concurrency would only queue behind the limiter.
    for name in ("greenhouse", "lever", "ashby", "workable"):
        assert ADAPTERS[name].concurrency == 1
    # Workday gives every tenant its own host, so it parallelises.
    assert ADAPTERS["workday"].concurrency > 1


def test_tier_four_sources_explain_themselves() -> None:
    """`list-adapters` must say why LinkedIn is missing, not stay silent."""
    for name in ("naukri_partner", "foundit_partner", "linkedin_partner"):
        assert "partnership" in UNAVAILABLE[name]


def test_every_unavailable_source_gives_a_reason() -> None:
    """Includes the vendors probed and rejected, not just Tier 4. A future
    reader should not have to re-run the investigation to learn why
    SmartRecruiters is missing."""
    assert UNAVAILABLE
    for name, reason in UNAVAILABLE.items():
        assert reason.strip(), f"{name} has no recorded reason"
        assert name not in ADAPTERS


def test_asking_for_a_tier_four_adapter_says_why() -> None:
    with pytest.raises(KeyError, match="partnership"):
        get_adapter_spec("naukri_partner")


def test_an_unknown_adapter_lists_the_real_ones() -> None:
    with pytest.raises(KeyError, match="Known adapters"):
        get_adapter_spec("monster")


def test_boards_file_parses_and_has_no_duplicates() -> None:
    boards = load_boards()
    for adapter, tokens in boards.items():
        assert adapter in ADAPTERS, f"boards.yaml names unknown adapter {adapter!r}"
        assert len(tokens) == len(set(tokens)), f"{adapter} has duplicate tokens"
