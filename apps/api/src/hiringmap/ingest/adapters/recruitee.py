"""Recruitee public offers API.

    https://{company}.recruitee.com/api/offers/

Public and unauthenticated. Offers carry a structured ``locations`` array with
ISO country codes, postal codes and street addresses, which makes this one of
the better sources for pin precision.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import AsyncIterator
from typing import Any

from hiringmap.enums import EmploymentType, JobSource, WorkMode
from hiringmap.ingest.client import CrawlClient, CrawlError
from hiringmap.ingest.types import RawCompany, RawJob, RawLocation
from hiringmap.logging import get_logger

log = get_logger(__name__)

_EMPLOYMENT_TYPES: dict[str, EmploymentType] = {
    "fulltime": EmploymentType.FULL_TIME,
    "fulltime_permanent": EmploymentType.FULL_TIME,
    "parttime": EmploymentType.PART_TIME,
    "parttime_permanent": EmploymentType.PART_TIME,
    "contract": EmploymentType.CONTRACT,
    "freelance": EmploymentType.CONTRACT,
    "temporary": EmploymentType.TEMPORARY,
    "internship": EmploymentType.INTERNSHIP,
    "apprenticeship": EmploymentType.INTERNSHIP,
}


class RecruiteeAdapter:
    name = "recruitee"
    source = JobSource.RECRUITEE
    priority = 30

    def __init__(self, client: CrawlClient, target: str) -> None:
        self.target = target
        self._client = client

    @property
    def offers_url(self) -> str:
        return f"https://{self.target}.recruitee.com/api/offers/"

    async def discover(self) -> AsyncIterator[RawJob]:
        payload = await self._client.get_json(self.offers_url)
        if not isinstance(payload, dict):
            raise CrawlError(f"recruitee board {self.target!r} returned an unexpected shape")

        offers = payload.get("offers")
        if not isinstance(offers, list):
            raise CrawlError(f"recruitee board {self.target!r} returned no offers array")

        for entry in offers:
            if not isinstance(entry, dict):
                continue
            # Only live postings; drafts and closed roles also appear here.
            if entry.get("status") not in (None, "published"):
                continue
            job = self._to_raw_job(entry)
            if job is not None:
                yield job

    def _to_raw_job(self, entry: dict[str, Any]) -> RawJob | None:
        title = entry.get("title")
        if not isinstance(title, str) or not title.strip():
            return None

        apply_url = entry.get("careers_apply_url") or entry.get("careers_url")
        if not isinstance(apply_url, str):
            return None
        raw_source_url = entry.get("careers_url")
        source_url = raw_source_url if isinstance(raw_source_url, str) else apply_url

        company_name = entry.get("company_name")
        company = RawCompany(
            name=str(company_name)
            if isinstance(company_name, str) and company_name
            else self.target.replace("-", " ").title(),
            careers_url=f"https://{self.target}.recruitee.com/",
        )

        remote = str(entry.get("remote")).lower() == "true"
        hybrid = entry.get("hybrid") is True
        work_mode: WorkMode | None = None
        if remote:
            work_mode = WorkMode.HYBRID if hybrid else WorkMode.REMOTE
        elif hybrid:
            work_mode = WorkMode.HYBRID

        employment_type: EmploymentType | None = None
        raw_type = entry.get("employment_type_code")
        if isinstance(raw_type, str):
            employment_type = _EMPLOYMENT_TYPES.get(raw_type.strip().lower())

        # Description and requirements are separate fields; the snippet cap
        # applies afterwards, so joining them loses nothing.
        description = " ".join(
            value
            for key in ("description", "requirements")
            if isinstance(value := entry.get(key), str) and value.strip()
        )

        department = entry.get("department")
        return RawJob(
            source=self.source,
            company=company,
            title=" ".join(title.split()),
            apply_url=apply_url,
            source_url=source_url,
            source_job_id=str(entry["id"]) if entry.get("id") is not None else None,
            locations=self._locations(entry, remote=remote),
            description_text=description or None,
            employment_type=employment_type,
            work_mode=work_mode,
            posted_at=_parse_timestamp(entry.get("published_at") or entry.get("created_at")),
            department=department if isinstance(department, str) and department else None,
        )

    def _locations(self, entry: dict[str, Any], *, remote: bool) -> list[RawLocation]:
        results: list[RawLocation] = []
        seen: set[str] = set()

        structured = entry.get("locations")
        if isinstance(structured, list):
            for item in structured:
                if not isinstance(item, dict):
                    continue
                parts = [
                    value.strip()
                    for value in (
                        item.get("street"),
                        item.get("city"),
                        item.get("state"),
                        item.get("country"),
                    )
                    if isinstance(value, str) and value.strip()
                ]
                if not parts:
                    continue
                raw = ", ".join(parts)
                if raw in seen:
                    continue
                seen.add(raw)
                code = item.get("country_code")
                postal = item.get("postal_code")
                results.append(
                    RawLocation(
                        raw=raw,
                        locality=item.get("street")
                        if isinstance(item.get("street"), str)
                        else None,
                        city=item.get("city") if isinstance(item.get("city"), str) else None,
                        state=item.get("state") if isinstance(item.get("state"), str) else None,
                        country=code.upper() if isinstance(code, str) and len(code) == 2 else None,
                        pincode=postal if isinstance(postal, str) and postal.isdigit() else None,
                        is_remote=remote,
                    )
                )

        if not results:
            city = entry.get("city")
            code = entry.get("country_code")
            if isinstance(city, str) and city.strip():
                results.append(
                    RawLocation(
                        raw=", ".join(
                            part
                            for part in (city, entry.get("country"))
                            if isinstance(part, str) and part.strip()
                        ),
                        city=city.strip(),
                        state=entry.get("state_name")
                        if isinstance(entry.get("state_name"), str)
                        else None,
                        country=code.upper() if isinstance(code, str) and len(code) == 2 else None,
                        is_remote=remote,
                    )
                )
        return results


def _parse_timestamp(value: Any) -> dt.datetime | None:
    """Recruitee writes "2026-08-05 09:41:37 UTC"."""
    if not isinstance(value, str) or not value.strip():
        return None
    cleaned = value.strip().removesuffix(" UTC")
    for text in (cleaned.replace(" ", "T"), cleaned[:10]):
        try:
            parsed = dt.datetime.fromisoformat(text)
        except ValueError:
            continue
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.UTC)
    return None
