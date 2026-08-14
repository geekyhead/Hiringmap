"""The dedup identity of a job.

Deliberately excludes the source's own job id. Two adapters describing the same
opening must land on the same fingerprint or the whole source-priority upgrade
path in the ingest pipeline does nothing. Which source we saw it at is recorded
in ``job_sources``, not baked into identity.

The tradeoff: a company with three separate reqs for the same title in the same
city collapses to one row. For a discovery product that is the right answer --
the candidate wants to know the role exists and where to apply.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

#: Legal suffixes that carry no identity. "Acme Pvt Ltd" and "Acme" are one
#: company. Word "technologies"/"labs"/"systems" are deliberately *not* here:
#: they distinguish real, different companies.
_LEGAL_SUFFIXES = (
    "private limited",
    "pvt ltd",
    "pvt limited",
    "private ltd",
    "limited",
    "ltd",
    "pvt",
    "incorporated",
    "inc",
    "llp",
    "llc",
    "corporation",
    "corp",
)

#: Trailing words that name a careers portal, not the employer. Aggregators
#: report the publisher as the company -- "Hitachi Careers" is Hitachi.
_PORTAL_SUFFIXES = ("careers", "career", "jobs", "recruitment", "hiring")
#: A domain-style name is the same company as the bare one: Amazon.com is
#: Amazon. Only stripped when something remains.
_DOMAIN_SUFFIX = re.compile(r"\.(com|in|io|co|net|org|ai|dev)$", re.IGNORECASE)

_NON_ALNUM = re.compile(r"[^a-z0-9]+")
_WHITESPACE = re.compile(r"\s+")


def normalize(value: str) -> str:
    """Lowercase, strip accents and punctuation, collapse whitespace."""
    decomposed = unicodedata.normalize("NFKD", value)
    ascii_only = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    lowered = ascii_only.casefold()
    cleaned = _NON_ALNUM.sub(" ", lowered)
    return _WHITESPACE.sub(" ", cleaned).strip()


def normalize_company(name: str) -> str:
    """Company name reduced to its identity.

    Strips legal suffixes, a domain ending, and a trailing portal word. Without
    the last two, an aggregator reporting "Amazon.com" and "Hitachi Careers"
    creates second company rows alongside "Amazon" and "Hitachi", splitting
    their jobs across two pins.
    """
    result = normalize(_DOMAIN_SUFFIX.sub("", name.strip()))
    changed = True
    while changed:
        changed = False
        for suffix in _LEGAL_SUFFIXES:
            if result.endswith(" " + suffix):
                result = result[: -(len(suffix) + 1)].strip()
                changed = True
        for suffix in _PORTAL_SUFFIXES:
            # Only when a real name precedes it, so a company actually called
            # "Careers" survives.
            if result.endswith(" " + suffix):
                result = result[: -(len(suffix) + 1)].strip()
                changed = True
    return result


def normalize_title(title: str) -> str:
    """Title reduced to the classifier cache key.

    Seniority and level markers stay: a Staff Engineer and an Intern are not
    the same opening, and the classifier wants the distinction too.
    """
    return normalize(title)


def slugify(value: str, *, max_length: int = 160) -> str:
    """URL-safe identifier. Company slugs are derived from the normalized name,
    so two adapters spelling a company differently still land on one row."""
    slug = normalize_company(value).replace(" ", "-")
    slug = re.sub(r"-{2,}", "-", slug).strip("-")
    return slug[:max_length].rstrip("-") or "unknown"


def job_fingerprint(company_name: str, title: str, city_normalized: str | None) -> str:
    """sha256 over company, title and city. Remote roles use an empty city."""
    parts = (
        normalize_company(company_name),
        normalize_title(title),
        normalize(city_normalized or ""),
    )
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()
