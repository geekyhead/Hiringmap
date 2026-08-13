"""LLM fallback for titles no rule matched.

Called at most once per distinct normalized title, ever -- the result is
written to ``title_classifications`` and every later sighting reads from there.
Off unless ``CLASSIFIER_LLM_ENABLED`` is set and a key is present.

Titles that arrive here are also logged, so the frequent ones can be promoted
into the ruleset and the fallback keeps shrinking.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from anthropic import APIError, AsyncAnthropic
from anthropic.types import TextBlock

from hiringmap.config import Settings, get_settings
from hiringmap.enums import Domain
from hiringmap.logging import get_logger

log = get_logger(__name__)

_DOMAIN_VALUES = ", ".join(member.value for member in Domain)

SYSTEM_PROMPT = (
    "You classify job titles into a fixed set of job families for an Indian "
    "job-discovery product.\n"
    f"Valid domains: {_DOMAIN_VALUES}.\n"
    "Reply with JSON only, no prose, in exactly this shape:\n"
    '{"domain": "<one of the valid domains>", "sub_domain": "<short label or null>", '
    '"confidence": <number between 0 and 1>}\n'
    "Use 'other' when the title genuinely does not fit any family. Do not invent "
    "domains outside the list."
)


@dataclass(frozen=True, slots=True)
class LLMClassification:
    domain: Domain
    sub_domain: str | None
    confidence: float


class LLMClassifier:
    def __init__(
        self,
        settings: Settings | None = None,
        *,
        client: AsyncAnthropic | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._client = client
        self.call_count = 0

    @property
    def is_enabled(self) -> bool:
        if not self._settings.classifier_llm_enabled:
            return False
        return bool(self._client or self._settings.anthropic_api_key)

    def _get_client(self) -> AsyncAnthropic:
        if self._client is None:
            self._client = AsyncAnthropic(api_key=self._settings.anthropic_api_key)
        return self._client

    async def classify(self, title: str) -> LLMClassification | None:
        if not self.is_enabled:
            return None

        try:
            self.call_count += 1
            response = await self._get_client().messages.create(
                model=self._settings.classifier_llm_model,
                max_tokens=150,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": f"Job title: {title}"}],
            )
        except APIError as exc:
            log.warning("classify.llm_failed", title=title, error=str(exc))
            return None

        text = "".join(
            block.text for block in response.content if isinstance(block, TextBlock)
        ).strip()
        return _parse(text, title)


def _parse(text: str, title: str) -> LLMClassification | None:
    # Models occasionally wrap JSON in a fence despite instructions.
    cleaned = text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        payload = json.loads(cleaned)
    except json.JSONDecodeError:
        log.warning("classify.llm_unparseable", title=title, response=text[:200])
        return None
    if not isinstance(payload, dict):
        return None

    raw_domain = payload.get("domain")
    if not isinstance(raw_domain, str):
        return None
    try:
        domain = Domain(raw_domain.strip().lower())
    except ValueError:
        log.warning("classify.llm_invalid_domain", title=title, domain=raw_domain)
        return None

    sub_domain = payload.get("sub_domain")
    confidence = payload.get("confidence")
    return LLMClassification(
        domain=domain,
        sub_domain=str(sub_domain)[:80] if isinstance(sub_domain, str) and sub_domain else None,
        confidence=float(confidence) if isinstance(confidence, int | float) else 0.5,
    )
