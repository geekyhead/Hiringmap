"""Domain classification: cache, then rules, then optionally an LLM.

The ``title_classifications`` table is what makes the LLM affordable. It is
keyed on the normalized title, so a title classified once is never classified
again -- not by the LLM, and not even by the rules.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.enums import ClassificationMethod, Domain
from hiringmap.ingest.classify.llm import LLMClassifier
from hiringmap.ingest.classify.rules import RuleSet, get_rules
from hiringmap.logging import get_logger
from hiringmap.models import TitleClassification

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Classification:
    domain: Domain
    sub_domain: str | None
    method: ClassificationMethod
    confidence: float | None


class Classifier:
    def __init__(
        self,
        session: AsyncSession,
        *,
        rules: RuleSet | None = None,
        llm: LLMClassifier | None = None,
    ) -> None:
        self._session = session
        self._rules = rules or get_rules()
        self._llm = llm or LLMClassifier()
        self._memo: dict[str, Classification] = {}
        #: Titles no rule matched, with counts. Promote the frequent ones into
        #: domain_rules.yaml and the LLM bill shrinks.
        self.unmatched: dict[str, int] = {}
        self.stats = {"memo": 0, "cache": 0, "rule": 0, "llm": 0, "fallback": 0}

    async def classify(
        self, title_normalized: str, *, department: str | None = None
    ) -> Classification:
        if not title_normalized:
            return Classification(Domain.OTHER, None, ClassificationMethod.RULE, 0.0)

        cached = self._memo.get(title_normalized)
        if cached is not None:
            self.stats["memo"] += 1
            return cached

        stored = await self._read(title_normalized)
        if stored is not None:
            self.stats["cache"] += 1
            self._memo[title_normalized] = stored
            return stored

        match = self._rules.classify(title_normalized)
        if match is not None:
            result = Classification(
                domain=match.domain,
                sub_domain=match.sub_domain,
                method=ClassificationMethod.RULE,
                confidence=1.0,
            )
            self.stats["rule"] += 1
            await self._write(title_normalized, result)
            self._memo[title_normalized] = result
            return result

        self.unmatched[title_normalized] = self.unmatched.get(title_normalized, 0) + 1

        # A department name is a weak but free signal; try it through the same
        # rules before spending an LLM call.
        if department:
            from hiringmap.fingerprint import normalize

            department_match = self._rules.classify(normalize(department))
            if department_match is not None:
                result = Classification(
                    domain=department_match.domain,
                    sub_domain=department_match.sub_domain,
                    method=ClassificationMethod.RULE,
                    confidence=0.6,
                )
                self.stats["rule"] += 1
                await self._write(title_normalized, result)
                self._memo[title_normalized] = result
                return result

        llm_result = await self._llm.classify(title_normalized)
        if llm_result is not None:
            result = Classification(
                domain=llm_result.domain,
                sub_domain=llm_result.sub_domain,
                method=ClassificationMethod.LLM,
                confidence=llm_result.confidence,
            )
            self.stats["llm"] += 1
            await self._write(title_normalized, result)
            self._memo[title_normalized] = result
            return result

        log.info("classify.unmatched", title=title_normalized)
        result = Classification(Domain.OTHER, None, ClassificationMethod.RULE, 0.0)
        self.stats["fallback"] += 1
        # Deliberately NOT cached: a title that fell through today should get
        # another chance once the ruleset grows or the LLM is switched on.
        self._memo[title_normalized] = result
        return result

    async def _read(self, title_normalized: str) -> Classification | None:
        row = (
            await self._session.execute(
                sa.select(
                    TitleClassification.domain,
                    TitleClassification.sub_domain,
                    TitleClassification.method,
                    TitleClassification.confidence,
                ).where(TitleClassification.title_normalized == title_normalized)
            )
        ).one_or_none()
        if row is None:
            return None
        domain, sub_domain, method, confidence = row
        return Classification(
            domain=Domain(domain),
            sub_domain=sub_domain,
            method=ClassificationMethod(method),
            confidence=confidence,
        )

    async def _write(self, title_normalized: str, result: Classification) -> None:
        await self._session.execute(
            insert(TitleClassification)
            .values(
                title_normalized=title_normalized,
                domain=result.domain,
                sub_domain=result.sub_domain,
                method=result.method,
                confidence=result.confidence,
            )
            .on_conflict_do_nothing(index_elements=["title_normalized"])
        )

    def report(self) -> dict[str, object]:
        top_unmatched = sorted(self.unmatched.items(), key=lambda kv: kv[1], reverse=True)[:20]
        return {
            **self.stats,
            "distinct_unmatched": len(self.unmatched),
            "top_unmatched": top_unmatched,
        }
