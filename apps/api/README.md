# apps/api

FastAPI backend. Owns the schema, the ingestion pipeline, and the public API.

## Running

Every command assumes the stack is up (`make up` from the repo root).

```bash
uv sync --all-extras
uv run alembic upgrade head
uv run python -m hiringmap.ingest run --adapter greenhouse
uv run python -m hiringmap.ingest stats
```

## Layout

```
src/hiringmap/
  config.py            Settings, environment-only
  db.py                Engine, session factory, Redis, FastAPI dependencies
  enums.py             Every enum, each backed by a native PostgreSQL type
  fingerprint.py       Dedup identity: normalization, slugify, job_fingerprint
  logging.py           structlog: console locally, JSON when deployed
  main.py              App factory
  schema_compare.py    Autogenerate filtering, shared by env.py and the tests
  api/v1/              Routes
  models/              SQLAlchemy models
  ingest/
    client.py          THE outbound HTTP client. Adapters have no other route out.
    robots.py          robots.txt fetch, cache and evaluation
    ratelimit.py       Per-host spacing
    protocol.py        The SourceAdapter contract
    adapters/          Tier 1 implementations + Tier 4 stubs
    geocode/           Gazetteer, provider chain, deterministic jitter
    classify/          Rules, LLM fallback, cache
    pipeline.py        The only place job data is written
    runner.py          Per-target crawl runs and crawl_runs bookkeeping
    probe.py           Board-token discovery
    cli.py             python -m hiringmap.ingest
    data/              gazetteer.yaml, domain_rules.yaml, boards.yaml
  scripts/seed.py      Development seed data
alembic/versions/      Migrations, numbered by hand
tests/                 Requires a live Postgres. No sqlite fallback, no network.
```

## The ingestion pipeline

```
discover -> normalize -> classify -> geocode -> fingerprint -> dedupe -> upsert
```

Each stage is independently testable and none of them know about each other.
Adapters produce `RawJob` and nothing else: they never touch the database,
never geocode, never classify, and never make an HTTP call of their own. A test
asserts that last one by grepping the adapter package for `httpx`.

**Everything outbound goes through `CrawlClient`.** It enforces robots.txt,
per-host rate limiting (1 req/sec default, slower if `Crawl-delay` asks), a
User-Agent naming us with a reachable contact URL, timeouts, and retry with
exponential backoff. In staging or production it refuses to start while
`CRAWL_CONTACT_URL` is still a placeholder.

**Dedup.** `fingerprint = sha256(company | title | city)`, with no source id in
it, so the same opening from two sources collides deliberately. On collision
the incumbent row wins unless the newcomer's source strictly outranks it
(`SOURCE_PRIORITY`), in which case `apply_url` and `canonical_source` upgrade.
Both sources are always recorded in `job_sources`.

**A job in two cities becomes two rows.** Not a duplicate — the role exists in
both places and a candidate filtering to Pune has to see it. Their fingerprints
differ by city.

**Expiry.** A job is expired once its own source has missed it in two
consecutive completed runs of the same target. "Two" is measured against
`crawl_runs.started_at` rather than a counter, and `crawl_runs.company_ids`
records what each run covered — without that, a board that drops to zero open
roles would expire nothing.

## Editing the data files without touching code

Both are YAML and both are validated by tests, so a mistake fails CI rather
than silently misplacing jobs.

`ingest/data/gazetteer.yaml` — cities and localities with coordinates and
aliases. City-level matches snap to a `tech_hub` centroid so pins land in the
office district, then get a deterministic ~300m jitter so they do not stack.

`ingest/data/domain_rules.yaml` — ordered title patterns, first match wins.
Ordering is the whole design: "Data Engineer" must be `data_ai` and "Sales
Engineer" must be `sales`, so the ambiguous compounds sit in a block at the
top. `python -m hiringmap.ingest run` prints the titles nothing matched;
promote the frequent ones.

## The sources

**Tier 1 — public ATS board APIs.** Greenhouse, Lever, Ashby. Documented,
keyless, one request per board. Target is a board token.

**Tier 2 — `jsonld_careers`.** schema.org `JobPosting` markup on a company's own
careers pages, found through `robots.txt` sitemap directives, then common
sitemap paths, then common careers paths. Target is a bare domain.

Bounded on purpose: at most 40 job pages per company, abandoned after 8
consecutive pages with no markup or 3 fetch failures. Its targets are separate
hosts, so it runs 8 at a time (`AdapterSpec.concurrency`) — raising that for a
Tier 1 adapter would do nothing, since the rate limiter serializes per host.

**Its target list is currently empty, and that is a finding, not an omission.**
All 159 candidate domains were probed on 2026-08-13 and every one returned zero
`JobPosting` markup. A direct check of 20 found 4 publishing some `ld+json`
(Organization, WebSite) and none publishing `JobPosting`. Indian careers pages
are overwhelmingly React shells that fetch openings from a private API after
load, or hand off to a hosted ATS. The brief assumed careers pages embed this
markup to reach Google for Jobs; in India, Naukri is the organic-reach channel,
so the incentive is not there. The adapter is kept because it is correct and
costs nothing while the list is empty — re-probe periodically, because this
will change.

**Tier 3 — licensed aggregators.** Not built. Flags and keys exist in config.

**Tier 4 — not built.** Documented stubs. See `adapters/naukri_partner.py`.

## Target discovery

Knowing what to crawl is the hard part; the adapters are easy. There are two
mechanisms, and they fail in different places, which is why both exist.

**Guessing** tries a name against every vendor:

```bash
make probe a=greenhouse       # from board_candidates.txt
```

Cheap and parallel, but the hit rate is about 5%, and it can never find a
company whose token does not resemble its name.

**Discovery** asks the company instead:

```bash
make discover                 # from careers_candidates.txt
```

It fetches each careers page and reads the ATS link out of the redirect or the
HTML. That is how Razorpay's board turned up as
`razorpaysoftwareprivatelimited` — guessing would never have produced it, and
it is also how both Workday tenants were found. It fails when a careers page
renders its ATS link in JavaScript, which in India is most of them.

Survivors from either route go into `ingest/data/boards.yaml`.

## Geocoding, and the one place the brief did not survive contact

Cache first, always — including cached misses. Then the shipped gazetteer, then
a Nominatim instance, then a paid provider.

**Public Nominatim is not usable and the code refuses it.**
`nominatim.openstreetmap.org/robots.txt` disallows `/search`, and the OSMF
usage policy separately forbids bulk geocoding, which is exactly what filling
this cache is. Point `NOMINATIM_BASE_URL` at a self-hosted instance and the
provider switches itself on; leave it at the public host and the chain is
gazetteer-only, which covers every metro that matters.

## Migrations

```bash
make revision m="add company logos"
make migrate
make downgrade
```

Two things are easy to trip over:

**Alembic applies the metadata naming convention on top of names given inside
`op.create_table`.** Pass the bare suffix for check constraints
(`name="salary_range_ordered"`), not the full name, or you get
`ck_jobs_ck_jobs_salary_range_ordered`.

**Expression indexes are invisible to autogenerate.** Trigram indexes and the
`COALESCE`-based unique index on `job_sources` are written by hand and listed in
`MIGRATION_OWNED_INDEXES`, which `schema_compare.include_object` skips. Add any
new expression index to that set or the drift test will fight you forever.

## Tests

```bash
uv run pytest
```

They create and drop `hiringmap_test` on every run, migrate it once, and give
each test a transaction that is rolled back afterwards. Nothing touches the dev
database and nothing touches the network — every adapter test runs against
recorded response shapes through `respx`.

Worth knowing what a few of them defend:

- `test_migrations.py` — models and migrations must describe the same database,
  and the baseline must roll back cleanly.
- `test_enums.py` — Python, PostgreSQL and `packages/shared-types/src/enums.ts`
  must all agree. Nothing else catches drift across those three.
- `test_client.py` — robots compliance, retry behaviour, and the refusal to
  crawl deployed under a placeholder identity.
- `test_pipeline.py` — dedup, source-priority upgrades, two-city fan-out, the
  India filter, and expiry.
- `test_classification.py` — rule ordering, which is where this gets subtly
  wrong if nobody is watching.
