"""Pulling structured facts out of free text.

Adapters rarely give us an experience band even though almost every Indian job
description states one. Recovering it is what makes the experience filter
useful rather than mostly empty.
"""

from __future__ import annotations

import re

#: "3-5 years", "3 to 5 years", "3–5 yrs"
_RANGE = re.compile(
    r"(\d{1,2})\s*(?:\+)?\s*(?:-|–|—|to)\s*(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)
#: "5+ years", "minimum 5 years", "at least 5 years"
_MINIMUM = re.compile(
    r"(?:(?:minimum|min|at least|over|more than)\s*)?(\d{1,2})\s*\+\s*(?:years?|yrs?)\b"
    r"|(?:minimum|min|at least|over|more than)\s+(\d{1,2})\s*(?:years?|yrs?)\b",
    re.IGNORECASE,
)
#: "5 years of experience"
_EXACT = re.compile(r"\b(\d{1,2})\s*(?:years?|yrs?)\s+(?:of\s+)?experience\b", re.IGNORECASE)

_FRESHER = re.compile(
    r"\b(freshers?|entry[ -]level|no (?:prior )?experience|graduate trainee)\b", re.IGNORECASE
)
_INTERN = re.compile(r"\bintern(ship)?\b", re.IGNORECASE)

#: Above this, the number is almost certainly not an experience requirement --
#: it is a company age, a headcount, or a salary figure.
MAX_PLAUSIBLE_YEARS = 30


def parse_experience(*texts: str | None) -> tuple[int | None, int | None]:
    """Best-effort (min_years, max_years) from title and description.

    Returns ``(None, None)`` when nothing plausible is found, which is the
    honest answer far more often than a guessed band would be.
    """
    for text in texts:
        if not text:
            continue

        match = _RANGE.search(text)
        if match:
            low, high = int(match.group(1)), int(match.group(2))
            if low <= high <= MAX_PLAUSIBLE_YEARS:
                return low, high

        match = _MINIMUM.search(text)
        if match:
            raw = match.group(1) or match.group(2)
            if raw is not None:
                low = int(raw)
                if low <= MAX_PLAUSIBLE_YEARS:
                    return low, None

        match = _EXACT.search(text)
        if match:
            years = int(match.group(1))
            if years <= MAX_PLAUSIBLE_YEARS:
                return years, None

    for text in texts:
        if not text:
            continue
        if _INTERN.search(text) or _FRESHER.search(text):
            return 0, 1

    return None, None
