# HiringMap

Map-first job discovery for India. Open a map, zoom into an area, see which
companies are hiring there, click through to apply at the source.

**Status: Phases 0–2 complete, Phase 3 underway.** Real jobs are ingested from
public ATS board APIs, a licensed aggregator, and careers-page discovery. The
map renders them: state and city rollups when zoomed out, individual company
pins when zoomed in (pushed apart in screen space so a crowd never hides a
name), a drawer with roles grouped by domain, and an apply redirect that logs
the click and sends the candidate to the source. Search covers both places and
job titles — typing "flutter" or "chartered accountant" suggests real openings
with live counts, not just cities.

## Platform at a glance

Live snapshot, not a fixed target — regenerate with `make ingest-stats`
(or `cd apps/api && uv run python -m hiringmap.ingest stats`). Last pulled
2026-08-18.

| Metric | Value |
| --- | --- |
| Companies | 7,532 |
| Active job postings | 13,177 |
| Expired postings retained for history | 2,680 |
| Cities with at least one job | 189, across 20 states |
| Distinct job titles | 11,312 |
| Job domains (filterable) | 13 |
| ATS boards crawled directly | 202 |
| Direct-employer apply links | 3,063 (23% of active postings) |

**Sources.** Two tiers doing different jobs:

| Tier | Source | Active jobs | What it's worth |
| --- | --- | ---: | --- |
| ATS boards | Workday | 741 | direct apply link |
| | Greenhouse | 770 | direct apply link |
| | Lever | 631 | direct apply link |
| | Workable | 572 | direct apply link |
| | Recruitee | 206 | direct apply link |
| | Ashby | 143 | direct apply link |
| Aggregator | JSearch | 10,114 | breadth; apply link often one hop from the employer |

ATS boards were found by reading each company's own careers page
(`make discover`), not by guessing tokens — guessing hits about 5% of the time
and can never find a board that doesn't resemble the company's name.

**Geocoding confidence:**

| Confidence | Locations | What it means |
| --- | ---: | --- |
| Exact | 209 | real coordinates from the source (JSON-LD, Adzuna-style APIs) |
| Locality | 35 | resolved to a named neighbourhood |
| City | 9,549 | resolved to the city; pin is deliberately scattered and badged `approx.` |

**Top cities by open jobs:** Bengaluru (1,907), Hyderabad (1,120), Pune
(1,023), Mumbai (973), Chennai (844), Gurugram (834), Noida (789), Kolkata
(635), Ahmedabad (616), Delhi (580).

**Work mode:** 12,583 onsite · 367 remote · 227 hybrid. Most Indian listings
simply don't say, and we don't guess.

**A real gap, stated rather than hidden:** only 2 of 13,177 active postings
disclose a salary. Indian job listings overwhelmingly omit it; the "Salary
shown" filter exists but has almost nothing to show yet.

**Test coverage:** 461 backend tests (pytest, live Postgres, no live network —
every adapter test runs against recorded response shapes), 11 frontend tests
(vitest).

## Quick start

```bash
make bootstrap        # containers, dependencies, migrations, seed
make ingest-all       # crawl the real boards (about 90 seconds)
make ingest-stats     # what landed
```

Then, in two terminals:

```bash
make api
```

```bash
make web
```

API on `:8000` (docs at `/docs`), web on `:3000`. `make help` lists everything.

## Layout

```
apps/api               FastAPI backend, ingestion pipeline, Alembic migrations
apps/web               Next.js App Router frontend
packages/shared-types  Enums and API types shared across the boundary
docker-compose.yml     Postgres 16 + PostGIS, Redis
```

## Prerequisites

- Docker (the database and Redis run in containers)
- [uv](https://docs.astral.sh/uv/) — manages Python 3.12 for you
- Node 24 and pnpm 11

## Decisions worth knowing

**The basemap needs a key before launch.** `pnpm dev` falls back to a keyless
CARTO style so the map renders with no signup, and the UI says so on screen.
Set `NEXT_PUBLIC_MAPTILER_KEY` (or a Protomaps URL) for anything public —
CARTO's free basemaps carry their own fair-use terms.

**The map is public.** No login to browse, search, or click through to a job.
Auth gates saved jobs, alerts, and a soft daily cap. Requiring login to see the
map would kill SEO and top-of-funnel, which is how this category grows.

**We do not scrape sites that prohibit it.** No Indeed, Naukri, Glassdoor,
Foundit, Monster or Shine adapters, and none of their links are ever the apply
destination. Coverage comes from public ATS board APIs (Greenhouse, Lever,
Ashby, Workday, Workable, Recruitee), schema.org `JobPosting` markup on company
careers pages, and a licensed aggregator (JSearch). Stub files exist for
remaining Tier 4 sources so a signed data partnership drops in behind the same
interface with no other changes.

**LinkedIn is an allowed apply destination, not a scrape target.** We still
never fetch linkedin.com. When the licensed aggregator already surfaces a
listing whose only apply link is a public LinkedIn posting, that link is used
— the same as any other aggregator redirect. `banned_apply_hosts` in
`config.py` is the enforcement point.

**We are not a job board.** We store a title, a location, a domain, a short
snippet and the canonical apply URL. Every apply click leaves the site. The
value added is discovery and geography, not republishing someone else's job
description.

**Fingerprints exclude the source's job id.** `sha256(company | title | city)`.
Including the source id would give the same opening two different fingerprints
when it arrives from two adapters, which defeats the entire point of
cross-source dedup. Provenance lives in `job_sources`.

**Derived identity does not fix itself.** Company slugs, job fingerprints and
domain classification are computed once, at write time, and cached. Changing
the normalization rules or the classifier ruleset does nothing for rows
already stored. Two idempotent, dry-run-by-default commands repair them in
place rather than requiring a re-crawl:

```bash
uv run python -m hiringmap.ingest reslug --apply        # after normalize_company changes
uv run python -m hiringmap.ingest reclassify --apply     # after domain_rules.yaml changes
```

**Pinned below latest, deliberately.** TypeScript 5.9 rather than 7.x, and
ESLint 9 rather than 10 — `typescript-eslint` caps at TypeScript `<6.1`, and
`eslint-plugin-react`/`import`/`jsx-a11y` cap at ESLint 9. Revisit when the
plugin ecosystem catches up.

**The PostGIS image is `imresamu/postgis`, not `postgis/postgis`.** The
official image publishes amd64 only and will not run on an Apple Silicon
machine. Same tag in `docker-compose.yml` and CI.

## Conventions

- mypy strict on the backend, `strict` plus `noUncheckedIndexedAccess` on the
  frontend, no `any`.
- Every schema change is an Alembic migration. Never edit one that has shipped.
  `tests/test_migrations.py` fails if the models and migrations disagree.
- Adapters never make raw HTTP calls or write to the database. One crawl client,
  one ingestion pipeline.
- Every adapter needs fixture-based tests. No live network calls in tests.
- Secrets come from the environment. `.env.example` lists every variable the
  project reads.

## Phases

| Phase | Scope | State |
| --- | --- | --- |
| 0 | Monorepo, schema, local stack, CI, seed | done |
| 1 | Ingestion: adapters, crawl client, geocoder, classifier, dedup | done |
| 2 | Map pins API, map page, drawer, apply redirect, auth | done |
| 3 | JSON-LD careers adapter, licensed aggregator, filters, role + place search | search and filters done; JSON-LD adapter built but its target list is empty (see [apps/api/README.md](apps/api/README.md)); Adzuna and a remote tab are still open |
| 4 | SEO pages, saved jobs, alerts, crawl-health dashboard | |
