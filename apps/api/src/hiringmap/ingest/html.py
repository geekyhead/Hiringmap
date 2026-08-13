"""Turning source HTML into the short snippet we are allowed to keep.

We store at most 500 characters of anyone else's job description. This module
is the only place that touches source prose, so the cap cannot be forgotten in
one adapter and honoured in another.
"""

from __future__ import annotations

import html
import re
from typing import Any

from selectolax.parser import HTMLParser

from hiringmap.models import SNIPPET_MAX_CHARS

_WHITESPACE = re.compile(r"\s+")
#: Boilerplate openings that waste the snippet budget without describing the role.
_LEADING_NOISE = re.compile(
    r"^(about (us|the company|the role)|company description|job description|overview)"
    r"\s*[:.\-–—]?\s*",
    re.IGNORECASE,
)


def html_to_text(value: Any) -> str | None:
    """Strip markup and collapse whitespace. Returns None for empty input.

    Greenhouse double-encodes its `content` field, so unescaping happens before
    parsing.
    """
    if not isinstance(value, str) or not value.strip():
        return None

    unescaped = html.unescape(value)
    text = HTMLParser(unescaped).text(separator=" ", strip=True) if "<" in unescaped else unescaped
    collapsed = _WHITESPACE.sub(" ", text).strip()
    return collapsed or None


def to_snippet(value: Any, limit: int = SNIPPET_MAX_CHARS) -> str | None:
    """A short, clean excerpt, never longer than the column allows.

    Truncates on a word boundary and appends an ellipsis so it never looks like
    the text was silently cut mid-sentence.
    """
    text = html_to_text(value)
    if text is None:
        return None

    text = _LEADING_NOISE.sub("", text).strip()
    if not text:
        return None
    if len(text) <= limit:
        return text

    # Leave room for the ellipsis, then back up to the last space.
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:.-") + "…"
