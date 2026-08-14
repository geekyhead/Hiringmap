"""An RFC 9309 robots.txt matcher.

Python's ``urllib.robotparser`` predates the standard and evaluates rules in
file order, so the first match wins. RFC 9309 (and Google's long-standing
implementation) say the *most specific* rule wins -- the longest matching
pattern, with Allow winning a tie.

The difference is not academic. Keka publishes:

    User-agent: *
    Disallow: /
    Allow: /careers

Under the stdlib reading, ``/careers/api/embedjobs`` is forbidden, because
``Disallow: /`` appears first. Under the standard it is allowed, because
``/careers`` is the longer match. We were excluding pages a site had gone out
of its way to permit -- being wrong in the polite direction is still wrong, and
it cost us real coverage.

Also supports the ``*`` wildcard and ``$`` end-anchor, which the stdlib ignores.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit

DEFAULT_AGENT = "*"


@dataclass(frozen=True, slots=True)
class Rule:
    allow: bool
    pattern: str
    regex: re.Pattern[str]

    @property
    def specificity(self) -> int:
        """Length of the raw pattern. RFC 9309 ranks by this."""
        return len(self.pattern)


@dataclass(slots=True)
class Group:
    agents: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    crawl_delay: float | None = None
    sitemaps: list[str] = field(default_factory=list)


def _compile(pattern: str) -> re.Pattern[str]:
    """robots.txt path patterns: `*` matches anything, `$` anchors the end."""
    anchored = pattern.endswith("$")
    body = pattern[:-1] if anchored else pattern
    parts = [re.escape(piece) for piece in body.split("*")]
    expression = ".*".join(parts)
    return re.compile(f"^{expression}{'$' if anchored else ''}")


class RobotsPolicy:
    """Parsed robots.txt with standards-compliant matching."""

    def __init__(self, groups: list[Group], sitemaps: list[str]) -> None:
        self._groups = groups
        self.sitemaps = tuple(sitemaps)

    @classmethod
    def parse(cls, text: str) -> RobotsPolicy:
        groups: list[Group] = []
        sitemaps: list[str] = []
        current: Group | None = None
        # Consecutive User-agent lines share one group of rules.
        expecting_agents = False

        for raw_line in text.splitlines():
            line = raw_line.split("#", 1)[0].strip()
            if not line or ":" not in line:
                continue
            field_name, _, value = line.partition(":")
            key = field_name.strip().lower()
            value = value.strip()
            if not value and key != "disallow":
                continue

            if key == "user-agent":
                if current is None or not expecting_agents:
                    current = Group()
                    groups.append(current)
                    expecting_agents = True
                current.agents.append(value.lower())
                continue

            if key == "sitemap":
                sitemaps.append(value)
                continue

            if current is None:
                # Rules before any User-agent line are not addressed to anyone.
                continue
            expecting_agents = False

            if key in {"allow", "disallow"}:
                if not value:
                    # "Disallow:" with no value means allow everything, which
                    # is expressed by simply having no rule.
                    continue
                current.rules.append(Rule(key == "allow", value, _compile(value)))
            elif key == "crawl-delay":
                try:
                    current.crawl_delay = float(value)
                except ValueError:
                    continue

        return cls(groups, sitemaps)

    def _group_for(self, user_agent: str) -> Group | None:
        """The most specific matching group.

        A token matching our agent beats the `*` wildcard, and a longer token
        beats a shorter one.
        """
        agent = user_agent.lower()
        best: Group | None = None
        best_score = -1
        for group in self._groups:
            for token in group.agents:
                if token == DEFAULT_AGENT:
                    score = 0
                elif token and token in agent:
                    score = len(token)
                else:
                    continue
                if score > best_score:
                    best, best_score = group, score
        return best

    def can_fetch(self, user_agent: str, url: str) -> bool:
        group = self._group_for(user_agent)
        if group is None or not group.rules:
            return True

        path = urlsplit(url).path or "/"
        query = urlsplit(url).query
        target = unquote(path) + (f"?{query}" if query else "")

        winner: Rule | None = None
        for rule in group.rules:
            if not rule.regex.match(target):
                continue
            # Longest pattern wins; Allow breaks a tie, per RFC 9309.
            if (
                winner is None
                or rule.specificity > winner.specificity
                or (rule.specificity == winner.specificity and rule.allow and not winner.allow)
            ):
                winner = rule
        return winner.allow if winner is not None else True

    def crawl_delay(self, user_agent: str) -> float | None:
        group = self._group_for(user_agent)
        return group.crawl_delay if group else None
