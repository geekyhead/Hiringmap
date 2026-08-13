"""Rules-based domain classification.

An ordered ruleset from ``data/domain_rules.yaml``, first match wins. Handles
the overwhelming majority of titles at zero cost and with no network call,
which is what makes the LLM fallback affordable.
"""

from __future__ import annotations

import functools
import pathlib
import re
from dataclasses import dataclass
from typing import Any

import yaml

from hiringmap.enums import Domain

RULES_PATH = pathlib.Path(__file__).resolve().parents[1] / "data" / "domain_rules.yaml"


@dataclass(frozen=True, slots=True)
class Rule:
    domain: Domain
    sub_domain: str | None
    include: tuple[re.Pattern[str], ...]
    exclude: tuple[re.Pattern[str], ...]

    def matches(self, title: str) -> bool:
        if any(pattern.search(title) for pattern in self.exclude):
            return False
        return any(pattern.search(title) for pattern in self.include)


@dataclass(frozen=True, slots=True)
class RuleMatch:
    domain: Domain
    sub_domain: str | None
    #: Index of the rule that fired. Useful when debugging ordering.
    rule_index: int


class RuleSet:
    def __init__(self, rules: list[Rule]) -> None:
        self._rules = rules

    def __len__(self) -> int:
        return len(self._rules)

    @property
    def rules(self) -> list[Rule]:
        return list(self._rules)

    def classify(self, title_normalized: str) -> RuleMatch | None:
        for index, rule in enumerate(self._rules):
            if rule.matches(title_normalized):
                return RuleMatch(rule.domain, rule.sub_domain, index)
        return None


def _compile(patterns: Any, context: str) -> tuple[re.Pattern[str], ...]:
    if patterns is None:
        return ()
    if not isinstance(patterns, list):
        raise ValueError(f"{context}: expected a list of patterns, got {type(patterns).__name__}")
    compiled: list[re.Pattern[str]] = []
    for pattern in patterns:
        if not isinstance(pattern, str):
            raise ValueError(f"{context}: pattern must be a string, got {pattern!r}")
        try:
            compiled.append(re.compile(pattern, re.IGNORECASE))
        except re.error as exc:
            raise ValueError(f"{context}: invalid regex {pattern!r}: {exc}") from exc
    return tuple(compiled)


def load_rules(path: pathlib.Path | None = None) -> RuleSet:
    source = path or RULES_PATH
    data = yaml.safe_load(source.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("rules"), list):
        raise ValueError(f"{source}: expected a top-level 'rules' list")

    rules: list[Rule] = []
    for index, entry in enumerate(data["rules"]):
        context = f"{source}: rule #{index}"
        if not isinstance(entry, dict):
            raise ValueError(f"{context}: must be a mapping")
        raw_domain = entry.get("domain")
        if not isinstance(raw_domain, str):
            raise ValueError(f"{context}: missing 'domain'")
        try:
            domain = Domain(raw_domain)
        except ValueError as exc:
            valid = ", ".join(member.value for member in Domain)
            raise ValueError(f"{context}: unknown domain {raw_domain!r}. Valid: {valid}") from exc

        include = _compile(entry.get("any"), context)
        if not include:
            raise ValueError(f"{context}: needs at least one pattern under 'any'")
        sub_domain = entry.get("sub_domain")
        rules.append(
            Rule(
                domain=domain,
                sub_domain=str(sub_domain) if isinstance(sub_domain, str) else None,
                include=include,
                exclude=_compile(entry.get("none"), context),
            )
        )
    return RuleSet(rules)


@functools.lru_cache(maxsize=1)
def get_rules() -> RuleSet:
    return load_rules()
