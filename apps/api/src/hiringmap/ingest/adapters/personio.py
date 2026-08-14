"""Personio public job feed.

    https://{company}.jobs.personio.de/xml

An XML feed, not JSON, and the only Tier 1 source that publishes an explicit
experience band -- ``yearsOfExperience`` arrives as "3-5" or "7-10", which is
exactly the filter the UI offers and normally has to be guessed from prose.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from xml.etree import ElementTree

from hiringmap.enums import EmploymentType, JobSource
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.locations import parse_location_string
from hiringmap.ingest.types import RawCompany, RawJob, RawLocation
from hiringmap.logging import get_logger

log = get_logger(__name__)

_EMPLOYMENT_TYPES: dict[str, EmploymentType] = {
    "permanent": EmploymentType.FULL_TIME,
    "full-time": EmploymentType.FULL_TIME,
    "part-time": EmploymentType.PART_TIME,
    "intern": EmploymentType.INTERNSHIP,
    "internship": EmploymentType.INTERNSHIP,
    "trainee": EmploymentType.INTERNSHIP,
    "working-student": EmploymentType.PART_TIME,
    "contractor": EmploymentType.CONTRACT,
    "freelance": EmploymentType.CONTRACT,
    "temporary": EmploymentType.TEMPORARY,
}


class PersonioAdapter:
    name = "personio"
    source = JobSource.PERSONIO
    priority = 30

    def __init__(self, client: CrawlClient, target: str) -> None:
        self.target = target
        self._client = client

    @property
    def feed_url(self) -> str:
        return f"https://{self.target}.jobs.personio.de/xml"

    async def discover(self) -> AsyncIterator[RawJob]:
        body = await self._client.get_bytes(self.feed_url)
        try:
            root = ElementTree.fromstring(body)
        except ElementTree.ParseError as exc:
            raise CrawlError(f"personio feed {self.target!r} is not valid XML: {exc}") from exc

        company = RawCompany(
            name=self.target.replace("-", " ").title(),
            careers_url=f"https://{self.target}.jobs.personio.de/",
        )

        for position in root.iter("position"):
            job = self._to_raw_job(position, company)
            if job is not None:
                yield job

    def _to_raw_job(self, position: ElementTree.Element, company: RawCompany) -> RawJob | None:
        title = _text(position, "name")
        job_id = _text(position, "id")
        if not title or not job_id:
            return None

        # A subcompany is the real employer when a group runs one shared feed.
        subcompany = _text(position, "subcompany")
        employer = (
            RawCompany(name=subcompany, careers_url=company.careers_url)
            if subcompany and subcompany.lower() not in {"", self.target.lower()}
            else company
        )

        offices = [office for office in (_text(position, "office"),) if office]
        extra = position.find("additionalOffices")
        if extra is not None:
            offices.extend(
                value for element in extra.iter("office") if (value := (element.text or "").strip())
            )

        locations: list[RawLocation] = []
        seen: set[str] = set()
        for office in offices:
            parsed = parse_location_string(office)
            if parsed is not None and parsed.raw not in seen:
                seen.add(parsed.raw)
                locations.append(parsed)

        employment_type: EmploymentType | None = None
        raw_type = _text(position, "employmentType")
        if raw_type:
            employment_type = _EMPLOYMENT_TYPES.get(raw_type.strip().lower())

        minimum, maximum = _experience(_text(position, "yearsOfExperience"))

        return RawJob(
            source=self.source,
            company=employer,
            title=title,
            apply_url=f"https://{self.target}.jobs.personio.de/job/{job_id}",
            source_url=f"https://{self.target}.jobs.personio.de/job/{job_id}",
            source_job_id=job_id,
            locations=locations,
            description_text=_text(position, "jobDescriptions"),
            employment_type=employment_type,
            experience_min_years=minimum,
            experience_max_years=maximum,
            posted_at=_parse_timestamp(_text(position, "createdAt")),
            department=_text(position, "department") or _text(position, "recruitingCategory"),
        )


def _text(element: ElementTree.Element, tag: str) -> str | None:
    found = element.find(tag)
    if found is None or found.text is None:
        return None
    value = " ".join(found.text.split())
    return value or None


def _experience(value: str | None) -> tuple[int | None, int | None]:
    """Personio writes "3-5", "7-10" or "lt-1"."""
    if not value:
        return None, None
    cleaned = value.strip().lower()
    if cleaned.startswith("lt-"):
        return 0, _int(cleaned[3:])
    if cleaned.endswith("+"):
        return _int(cleaned[:-1]), None
    if "-" in cleaned:
        low, _, high = cleaned.partition("-")
        return _int(low), _int(high)
    single = _int(cleaned)
    return single, single


def _int(value: str) -> int | None:
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if 0 <= parsed <= 50 else None


def _parse_timestamp(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)
