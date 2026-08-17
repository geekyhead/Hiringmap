"""Domain classification: the ruleset, its ordering, and the cache."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from hiringmap.enums import ClassificationMethod, Domain
from hiringmap.fingerprint import normalize_title
from hiringmap.ingest.classify.classifier import Classifier
from hiringmap.ingest.classify.llm import LLMClassification, LLMClassifier, _parse
from hiringmap.ingest.classify.rules import get_rules, load_rules
from hiringmap.models import TitleClassification


def classify(title: str) -> Domain | None:
    match = get_rules().classify(normalize_title(title))
    return match.domain if match else None


def test_ruleset_file_is_valid() -> None:
    """Guards the YAML a non-engineer is expected to edit."""
    rules = load_rules()
    assert len(rules) >= 30


@pytest.mark.parametrize(
    ("title", "domain"),
    [
        # Engineering
        ("Senior Backend Engineer", Domain.ENGINEERING),
        ("Staff Site Reliability Engineer", Domain.ENGINEERING),
        ("Android Engineer II", Domain.ENGINEERING),
        ("SDE-2", Domain.ENGINEERING),
        ("Full Stack Developer", Domain.ENGINEERING),
        ("QA Automation Engineer", Domain.ENGINEERING),
        ("Engineering Manager", Domain.ENGINEERING),
        ("Physical Design Engineer", Domain.ENGINEERING),
        ("Information Security Engineer", Domain.ENGINEERING),
        # Data and AI
        ("Data Scientist, Risk", Domain.DATA_AI),
        ("Machine Learning Engineer, Fraud", Domain.DATA_AI),
        ("Senior Data Engineer", Domain.DATA_AI),
        ("Analytics Engineer", Domain.DATA_AI),
        ("Business Intelligence Developer", Domain.DATA_AI),
        ("MLOps Engineer", Domain.DATA_AI),
        # Everything else
        ("Product Manager, Merchant Platform", Domain.PRODUCT),
        ("Staff Product Designer", Domain.DESIGN),
        ("UX Researcher", Domain.DESIGN),
        ("Enterprise Account Executive", Domain.SALES),
        ("Inside Sales Executive", Domain.SALES),
        ("Growth Marketing Manager", Domain.MARKETING),
        ("Finance Controller", Domain.FINANCE),
        ("Talent Acquisition Partner", Domain.HR),
        ("Legal Counsel, Contracts", Domain.LEGAL),
        ("Compliance Analyst", Domain.LEGAL),
        ("Customer Success Associate", Domain.SUPPORT),
        ("Operations Program Manager", Domain.OPERATIONS),
        ("Category Manager, Apparel", Domain.OPERATIONS),
        ("Research Scientist", Domain.RESEARCH),
    ],
)
def test_titles_classify_correctly(title: str, domain: Domain) -> None:
    assert classify(title) == domain


@pytest.mark.parametrize(
    ("title", "domain"),
    [
        # These are the reason rule ORDER matters. Each would land in the wrong
        # domain if the generic rule ran first.
        ("Data Engineer", Domain.DATA_AI),
        ("Sales Engineer", Domain.SALES),
        ("Solutions Engineer", Domain.SUPPORT),
        ("Solutions Architect", Domain.SUPPORT),
        ("Support Engineer", Domain.SUPPORT),
        ("Product Marketing Manager", Domain.MARKETING),
        ("Technical Recruiter", Domain.HR),
        ("Technical Program Manager", Domain.OPERATIONS),
        ("Product Designer", Domain.DESIGN),
        ("Revenue Operations Manager", Domain.FINANCE),
        ("Research Engineer", Domain.RESEARCH),
    ],
)
def test_ambiguous_compounds_beat_the_generic_rules(title: str, domain: Domain) -> None:
    assert classify(title) == domain


def test_user_research_is_design_not_research() -> None:
    """The `none` exclusion list earning its keep."""
    assert classify("User Researcher") == Domain.DESIGN


def test_unknown_title_matches_nothing() -> None:
    assert classify("Chief Vibes Officer") is None


async def test_classifier_caches_a_rule_result(session: AsyncSession) -> None:
    classifier = Classifier(session)
    result = await classifier.classify(normalize_title("Senior Backend Engineer"))
    assert result.domain is Domain.ENGINEERING
    assert result.method is ClassificationMethod.RULE

    stored = (
        await session.execute(sa.select(sa.func.count()).select_from(TitleClassification))
    ).scalar_one()
    assert stored == 1


async def test_a_title_is_only_classified_once(session: AsyncSession) -> None:
    """The whole point of the cache: one decision per distinct title, ever."""
    first = Classifier(session)
    await first.classify(normalize_title("Senior Backend Engineer"))
    assert first.stats["rule"] == 1

    second = Classifier(session)
    result = await second.classify(normalize_title("Senior Backend Engineer"))
    assert result.domain is Domain.ENGINEERING
    assert second.stats["cache"] == 1
    assert second.stats["rule"] == 0


async def test_unmatched_titles_are_recorded_for_promotion(session: AsyncSession) -> None:
    classifier = Classifier(session)
    await classifier.classify(normalize_title("Chief Vibes Officer"))
    assert "chief vibes officer" in classifier.unmatched
    assert classifier.report()["distinct_unmatched"] == 1


async def test_unmatched_titles_are_not_cached(session: AsyncSession) -> None:
    """A title that fell through today deserves another chance once the rules
    grow or the LLM is switched on."""
    classifier = Classifier(session)
    await classifier.classify(normalize_title("Chief Vibes Officer"))
    stored = (
        await session.execute(sa.select(sa.func.count()).select_from(TitleClassification))
    ).scalar_one()
    assert stored == 0


async def test_department_is_used_before_spending_an_llm_call(session: AsyncSession) -> None:
    classifier = Classifier(session)
    result = await classifier.classify(
        normalize_title("Chief Vibes Officer"), department="Engineering"
    )
    assert result.domain is Domain.ENGINEERING
    assert result.confidence == 0.6


async def test_llm_is_used_when_rules_and_department_both_miss(session: AsyncSession) -> None:
    class StubLLM(LLMClassifier):
        def __init__(self) -> None:
            super().__init__()
            self.calls: list[str] = []

        @property
        def is_enabled(self) -> bool:
            return True

        async def classify(self, title: str) -> LLMClassification | None:
            self.calls.append(title)
            return LLMClassification(Domain.OPERATIONS, "Culture", 0.72)

    stub = StubLLM()
    classifier = Classifier(session, llm=stub)
    result = await classifier.classify(normalize_title("Chief Vibes Officer"))

    assert stub.calls == ["chief vibes officer"]
    assert result.domain is Domain.OPERATIONS
    assert result.method is ClassificationMethod.LLM
    assert result.confidence == 0.72


async def test_llm_result_is_cached_so_it_is_never_called_twice(session: AsyncSession) -> None:
    class CountingLLM(LLMClassifier):
        def __init__(self) -> None:
            super().__init__()
            self.count = 0

        @property
        def is_enabled(self) -> bool:
            return True

        async def classify(self, title: str) -> LLMClassification | None:
            self.count += 1
            return LLMClassification(Domain.OTHER, None, 0.5)

    llm = CountingLLM()
    await Classifier(session, llm=llm).classify(normalize_title("Chief Vibes Officer"))
    await Classifier(session, llm=llm).classify(normalize_title("Chief Vibes Officer"))
    assert llm.count == 1


def test_llm_is_disabled_without_a_key() -> None:
    from hiringmap.config import Settings

    assert not LLMClassifier(Settings(classifier_llm_enabled=True, anthropic_api_key="")).is_enabled
    assert not LLMClassifier(
        Settings(classifier_llm_enabled=False, anthropic_api_key="sk-test")
    ).is_enabled


@pytest.mark.parametrize(
    "response",
    [
        '{"domain": "engineering", "sub_domain": "Backend", "confidence": 0.9}',
        '```json\n{"domain": "engineering", "sub_domain": "Backend", "confidence": 0.9}\n```',
    ],
)
def test_llm_response_parsing_tolerates_a_code_fence(response: str) -> None:
    parsed = _parse(response, "backend engineer")
    assert parsed is not None
    assert parsed.domain is Domain.ENGINEERING


@pytest.mark.parametrize(
    "response",
    ["not json at all", '{"domain": "wizardry"}', "{}", '{"domain": 42}'],
)
def test_llm_garbage_is_rejected_rather_than_guessed(response: str) -> None:
    assert _parse(response, "backend engineer") is None


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        # Variants the ruleset used to miss. Each was a real listing spelling
        # found sitting in `other`, not an invented example.
        ("operation manager", Domain.OPERATIONS),
        ("senior project management analyst", Domain.OPERATIONS),
        ("manager product management", Domain.PRODUCT),
        ("product management intern", Domain.PRODUCT),
        ("customer care support officer", Domain.SUPPORT),
        ("customer relations executive", Domain.SUPPORT),
        ("bpo chat support international", Domain.SUPPORT),
        ("bps voice process associate", Domain.SUPPORT),
        ("telecaller job in ahmedabad", Domain.SUPPORT),
        ("area collections manager lending collections", Domain.FINANCE),
        ("australian credit analyst", Domain.FINANCE),
        ("client relationship manager", Domain.SALES),
        ("junior recruitment executive", Domain.HR),
        ("executive secretary", Domain.OPERATIONS),
    ],
)
def test_listing_spellings_that_used_to_fall_through(title: str, expected: Domain) -> None:
    match = get_rules().classify(title)
    assert match is not None, f"{title!r} still unmatched"
    assert match.domain is expected


@pytest.mark.parametrize(
    "title",
    [
        "iiser pune recruitments assistant professor grade i position",
        "off campus drive 2026 batch",
    ],
)
def test_a_hiring_event_in_the_title_is_not_an_hr_job(title: str) -> None:
    """Indian listings advertise the hiring event in the title. "Recruitments"
    there describes how the post is being filled, not what the post is."""
    match = get_rules().classify(title)
    assert match is None or match.domain is not Domain.HR


def test_the_hiring_event_exclusion_does_not_swallow_the_actual_job() -> None:
    """The exclusion must only suppress the wrong answer, not the right one:
    this is a support role advertised via a recruitment drive."""
    match = get_rules().classify("mega recruitment drive global chat support freshers")
    assert match is not None
    assert match.domain is Domain.SUPPORT
