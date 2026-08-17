"""Application settings. Environment only -- nothing is read from a file at
runtime except the ``.env`` convenience load for local development."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Reserved TLDs that can never belong to us. A contact URL on one of these is
#: a placeholder, and crawling anyone's server while advertising an
#: unreachable contact address is how a bot earns a permanent block.
PLACEHOLDER_TLDS = (".example", ".invalid", ".test", ".localhost")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Core ---------------------------------------------------------------
    environment: Literal["local", "ci", "staging", "production"] = "local"
    log_level: Literal["debug", "info", "warning", "error"] = "info"
    log_format: Literal["console", "json"] = "console"

    database_url: str = "postgresql+asyncpg://hiringmap:hiringmap@localhost:55432/hiringmap"
    redis_url: str = "redis://localhost:56379/0"
    cors_origins: str = "http://localhost:3000"

    # --- Crawl client (Phase 1) ---------------------------------------------
    crawl_user_agent: str = "HiringMapBot/0.1"
    crawl_contact_url: str = "https://hiringmap.example/bot"
    crawl_default_rate_limit_per_sec: float = 1.0
    crawl_timeout_seconds: int = 20
    crawl_max_retries: int = 3
    crawl_respect_robots: bool = True

    # --- Geocoding (Phase 1) ------------------------------------------------
    nominatim_base_url: str = "https://nominatim.openstreetmap.org"
    nominatim_rate_limit_per_sec: float = 1.0
    geocode_fallback_provider: str = ""
    geocode_fallback_api_key: str = ""

    # --- Classification (Phase 1) -------------------------------------------
    classifier_llm_enabled: bool = False
    anthropic_api_key: str = ""
    classifier_llm_model: str = "claude-haiku-4-5-20251001"

    # --- Adapter flags ------------------------------------------------------
    adapter_greenhouse_enabled: bool = True
    adapter_lever_enabled: bool = True
    adapter_ashby_enabled: bool = True
    adapter_workable_enabled: bool = True
    adapter_recruitee_enabled: bool = True
    adapter_personio_enabled: bool = True
    adapter_workday_enabled: bool = True
    adapter_jsonld_careers_enabled: bool = True
    # Tier 3 aggregator. Reaches jobs no ATS board exposes, at the cost of
    # indirect provenance -- see adapters/jsearch.py.
    adapter_jsearch_enabled: bool = False
    jsearch_api_key: str = ""
    jsearch_endpoint: str = "https://prod.api.market/api/mcp/openwebninja/jobsearch"
    #: Publishers whose own terms we have chosen not to take data from. The
    #: aggregator surfaces their listings; excluding them upstream keeps the
    #: "no Naukri/Indeed" rule true no matter which source we add.
    #:
    #: LinkedIn is deliberately not on this list. The rule it came from was
    #: about *scraping* -- we do not fetch LinkedIn and never have. Taking a
    #: listing a licensed aggregator already carries, and linking a candidate
    #: to the public posting, is the same thing we do for bebee and jobaaj.
    jsearch_excluded_publishers: str = "Indeed,Naukri,Glassdoor,Foundit,Monster,Shine"
    #: Hosts we refuse to send an applicant to, matched against the apply link
    #: itself. ``exclude_job_publishers`` only filters who *published* the
    #: listing; the same excluded site can still turn up inside apply_options
    #: and get chosen as the destination. This is the second half of the rule.
    #:
    #: A direct employer link still wins when one exists -- see
    #: ``_best_apply_link``. These hosts are only ever a last resort.
    banned_apply_hosts: str = (
        "indeed.com,naukri.com,naukrigulf.com,glassdoor.com,glassdoor.co.in,"
        "foundit.in,foundit.hk,foundit.sg,monster.com,shine.com,iimjobs.com"
    )

    @property
    def banned_apply_host_set(self) -> frozenset[str]:
        return frozenset(
            host.strip().lower() for host in self.banned_apply_hosts.split(",") if host.strip()
        )

    adapter_adzuna_enabled: bool = False
    adzuna_app_id: str = ""
    adzuna_app_key: str = ""
    adapter_jooble_enabled: bool = False
    jooble_api_key: str = ""
    adapter_careerjet_enabled: bool = False
    careerjet_affiliate_id: str = ""

    # --- Freshness ----------------------------------------------------------
    job_hard_ttl_days: int = 45
    job_default_max_age_days: int = 30
    job_missed_runs_before_expiry: int = 2
    dead_link_strikes: int = 3

    # --- Auth (Phase 2) -----------------------------------------------------
    supabase_url: str = ""
    supabase_anon_key: str = ""
    supabase_jwt_secret: str = ""
    supabase_service_role_key: str = ""

    # --- Storage (Phase 2) --------------------------------------------------
    s3_endpoint_url: str = ""
    s3_bucket: str = "hiringmap-logos"
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_public_base_url: str = ""
    logo_dev_api_key: str = ""

    # --- Rate limiting (Phase 2) --------------------------------------------
    rate_limit_anon: str = "60/minute"
    rate_limit_authenticated: str = "300/minute"

    # Overridden by tests so a run can never touch the dev database.
    test_database_url: str = Field(
        default="postgresql+asyncpg://hiringmap:hiringmap@localhost:55432/hiringmap_test"
    )

    @field_validator("database_url", "test_database_url")
    @classmethod
    def _require_async_driver(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "database_url must use the asyncpg driver "
                "(postgresql+asyncpg://...); the app and Alembic both run async"
            )
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def crawl_user_agent_header(self) -> str:
        """What every outbound request identifies itself as.

        The contact URL is inline so a site owner who sees us in their logs can
        reach a human instead of reaching for a firewall rule.
        """
        return f"{self.crawl_user_agent} (+{self.crawl_contact_url})"

    @property
    def crawl_identity_is_placeholder(self) -> bool:
        host = (urlsplit(self.crawl_contact_url).hostname or "").lower()
        if not host:
            return True
        return any(host == tld.lstrip(".") or host.endswith(tld) for tld in PLACEHOLDER_TLDS)

    @property
    def licensed_api_origins(self) -> frozenset[str]:
        """Origins we hold a paid subscription to, exempt from robots.txt.

        robots.txt governs crawlers: agents that discover and index content
        they were not invited to. It does not govern an authenticated client
        calling an API it has bought. api.market publishes `Disallow: /api/`
        to keep search engines out of its endpoint URLs -- reading that as
        "subscribers may not call the product" would make the product
        unusable, which is plainly not the intent.

        This is deliberately narrow: an origin only lands here when a key for
        it is configured, so it can never silently exempt something we are
        merely crawling. Contrast Nominatim, where robots *and* the published
        usage policy both said no -- there the answer was to stop.
        """
        origins: set[str] = set()
        if self.jsearch_api_key and self.jsearch_endpoint:
            parts = urlsplit(self.jsearch_endpoint)
            if parts.scheme and parts.netloc:
                origins.add(f"{parts.scheme}://{parts.netloc}")
        return frozenset(origins)

    def check_crawl_identity(self) -> None:
        """Fail loudly rather than crawl the internet anonymously.

        Local runs against public ATS APIs with a placeholder are fine. A
        deployed crawler with nowhere to complain to is not.
        """
        if self.environment in ("staging", "production") and self.crawl_identity_is_placeholder:
            raise RuntimeError(
                f"CRAWL_CONTACT_URL is still a placeholder ({self.crawl_contact_url!r}) "
                f"in environment={self.environment!r}. Set it to a real, reachable URL "
                "on a domain we own before crawling anything."
            )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Cached accessor. Call ``get_settings.cache_clear()`` in tests that need
    to re-read the environment."""
    return Settings()
