# apps/api

FastAPI backend. Owns the schema, the ingestion pipeline, and the public API.

## Running

Every command assumes the stack is up (`make up` from the repo root).

```bash
uv sync --all-extras
uv run alembic upgrade head
uv run python -m hiringmap.scripts.seed
uv run uvicorn hiringmap.main:app --reload --port 8000
```

## Layout

```
src/hiringmap/
  config.py           Settings, environment-only
  db.py               Engine, session factory, Redis, FastAPI dependencies
  enums.py            Every enum, each backed by a native PostgreSQL type
  fingerprint.py      Dedup identity: normalization + job_fingerprint()
  logging.py          structlog: console locally, JSON when deployed
  main.py             App factory
  schema_compare.py   Autogenerate filtering, shared by env.py and the tests
  api/v1/             Routes
  models/             SQLAlchemy models
  scripts/seed.py     Development seed data
alembic/versions/     Migrations, numbered by hand
tests/                Requires a live Postgres. No sqlite fallback.
```

## Migrations

```bash
make revision m="add company logos"   # autogenerate
make migrate                          # upgrade head
make downgrade                        # back one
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
database.

Worth knowing what a few of them defend:

- `test_migrations.py` — models and migrations must describe the same database,
  and the baseline must roll back cleanly.
- `test_enums.py` — Python, PostgreSQL and `packages/shared-types/src/enums.ts`
  must all agree. Nothing else catches drift across those three.
- `test_schema.py` — the constraints are enforced by Postgres, not by hope.
- `test_fingerprint.py` — cross-source dedup behaviour.
