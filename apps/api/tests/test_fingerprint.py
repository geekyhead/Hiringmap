"""Dedup identity.

The behaviour these tests pin down is the reason cross-source dedup works at
all, so they are worth more than they look.
"""

from __future__ import annotations

import pytest

from hiringmap.fingerprint import (
    job_fingerprint,
    normalize,
    normalize_company,
    normalize_title,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Bengaluru", "bengaluru"),
        ("  Extra   Space  ", "extra space"),
        ("Sr. Engineer (Backend)", "sr engineer backend"),
        ("Café Ops", "cafe ops"),
        ("C++ Developer", "c developer"),
        ("", ""),
    ],
)
def test_normalize(raw: str, expected: str) -> None:
    assert normalize(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Acme Technologies Pvt Ltd", "acme technologies"),
        ("Acme Technologies Private Limited", "acme technologies"),
        ("ACME TECHNOLOGIES", "acme technologies"),
        ("Acme Technologies, Inc.", "acme technologies"),
        ("Acme Technologies LLP", "acme technologies"),
        # "Labs" and "Systems" distinguish real companies and must survive.
        ("Kaveri Semiconductor Labs", "kaveri semiconductor labs"),
    ],
)
def test_normalize_company_strips_only_legal_suffixes(raw: str, expected: str) -> None:
    assert normalize_company(raw) == expected


def test_same_role_from_two_sources_has_one_fingerprint() -> None:
    """The whole point. Greenhouse and Adzuna describing one opening must
    collapse onto a single job row."""
    from_greenhouse = job_fingerprint(
        "Acme Technologies Pvt Ltd", "Senior Backend Engineer", "Bengaluru"
    )
    from_aggregator = job_fingerprint("ACME Technologies", "senior backend engineer", "bengaluru")
    assert from_greenhouse == from_aggregator


def test_different_city_is_a_different_job() -> None:
    blr = job_fingerprint("Acme", "Backend Engineer", "Bengaluru")
    pune = job_fingerprint("Acme", "Backend Engineer", "Pune")
    assert blr != pune


def test_different_seniority_is_a_different_job() -> None:
    senior = job_fingerprint("Acme", "Senior Backend Engineer", "Bengaluru")
    junior = job_fingerprint("Acme", "Backend Engineer", "Bengaluru")
    assert senior != junior


def test_remote_roles_share_an_empty_city_slot() -> None:
    remote = job_fingerprint("Acme", "Backend Engineer", None)
    empty = job_fingerprint("Acme", "Backend Engineer", "")
    assert remote == empty


def test_fingerprint_is_stable_across_runs() -> None:
    """Hash-based, not random. A rerun of an adapter must not create new rows."""
    assert job_fingerprint("Acme", "Backend Engineer", "Bengaluru") == job_fingerprint(
        "Acme", "Backend Engineer", "Bengaluru"
    )


def test_fingerprint_is_sha256_hex() -> None:
    value = job_fingerprint("Acme", "Backend Engineer", "Bengaluru")
    assert len(value) == 64
    assert set(value) <= set("0123456789abcdef")


def test_title_normalization_keeps_distinct_titles_distinct() -> None:
    assert normalize_title("Data Scientist") != normalize_title("Data Engineer")


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Amazon.com", "Amazon"),
        ("Hitachi Careers", "Hitachi"),
        ("Cisco Careers", "Cisco"),
        ("Zerodha.in", "Zerodha"),
        ("Freshworks Jobs", "Freshworks"),
    ],
)
def test_portal_and_domain_names_are_the_same_company(a: str, b: str) -> None:
    """Aggregators report the publisher as the employer. Without this,
    "Hitachi Careers" becomes a second company alongside "Hitachi" and their
    jobs split across two pins.
    """
    assert normalize_company(a) == normalize_company(b)


def test_a_company_actually_called_careers_survives() -> None:
    assert normalize_company("Careers") == "careers"
