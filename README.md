# HiringMap

Map-first job discovery for India. Open a map, zoom into an area, see which
companies are hiring there, click through to apply at the source.

**Status: Phases 0–2 complete.** Real jobs are ingested from public ATS board
APIs, and the map renders them: state and city rollups when zoomed out,
individual company pins when zoomed in, a drawer with roles grouped by domain,
and an apply redirect that logs the click and sends you to the source.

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

**We do not scrape sites that prohibit it.** No LinkedIn, Indeed, Naukri,
Glassdoor or Foundit adapters. Coverage comes from public ATS board APIs
(Greenhouse, Lever, Ashby), schema.org `JobPosting` markup on company careers
pages, and licensed aggregators. Stub files exist for the Tier 4 sources so a
signed data partnership drops in behind the same interface with no other
changes.

**We are not a job board.** We store a title, a location, a domain, a short
snippet and the canonical apply URL. Every apply click leaves the site. The
value added is discovery and geography, not republishing someone else's job
description.

**Fingerprints exclude the source's job id.** `sha256(company | title | city)`.
Including the source id would give the same opening two different fingerprints
when it arrives from two adapters, which defeats the entire point of
cross-source dedup. Provenance lives in `job_sources`.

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
| 3 | JSON-LD careers adapter, Adzuna, filters, search, remote tab | |
| 4 | SEO pages, saved jobs, alerts, crawl-health dashboard | |
