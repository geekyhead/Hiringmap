UV ?= $(shell command -v uv 2>/dev/null || echo $(HOME)/Library/Python/3.13/bin/uv)
API := apps/api

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

.PHONY: up
up: ## Start Postgres+PostGIS and Redis, wait until healthy
	docker compose up -d --wait

.PHONY: down
down: ## Stop containers (keeps the data volume)
	docker compose down

.PHONY: nuke
nuke: ## Stop containers AND delete the database volume
	docker compose down -v

.PHONY: install
install: ## Install backend and frontend dependencies
	cd $(API) && $(UV) sync --all-extras
	pnpm install

.PHONY: migrate
migrate: ## Apply all migrations
	cd $(API) && $(UV) run alembic upgrade head

.PHONY: downgrade
downgrade: ## Roll back one migration
	cd $(API) && $(UV) run alembic downgrade -1

.PHONY: revision
revision: ## Autogenerate a migration: make revision m="add x"
	cd $(API) && $(UV) run alembic revision --autogenerate -m "$(m)"

.PHONY: seed
seed: ## Load the development seed dataset (idempotent)
	cd $(API) && $(UV) run python -m hiringmap.scripts.seed

.PHONY: ingest
ingest: ## Crawl one adapter: make ingest a=greenhouse
	cd $(API) && $(UV) run python -m hiringmap.ingest run --adapter $(a)

.PHONY: ingest-all
ingest-all: ## Crawl every enabled adapter
	for a in greenhouse lever ashby workable recruitee personio workday jsonld_careers; do \
		(cd $(API) && $(UV) run python -m hiringmap.ingest run --adapter $$a) || exit 1; \
	done

.PHONY: ingest-stats
ingest-stats: ## Live counts: companies, jobs, cities, geocode confidence
	cd $(API) && $(UV) run python -m hiringmap.ingest stats

.PHONY: adapters
adapters: ## List adapters, their flags, and their target counts
	cd $(API) && $(UV) run python -m hiringmap.ingest list-adapters

.PHONY: discover
discover: ## Read ATS board tokens off company careers pages
	cd $(API) && $(UV) run python -m hiringmap.ingest discover \
		--domains src/hiringmap/ingest/data/careers_candidates.txt

.PHONY: probe
probe: ## Find live board tokens: make probe a=greenhouse
	cd $(API) && $(UV) run python -m hiringmap.ingest probe \
		--adapter $(a) --tokens src/hiringmap/ingest/data/board_candidates.txt

.PHONY: api
api: ## Run the API with reload
	cd $(API) && $(UV) run uvicorn hiringmap.main:app --reload --port 8000

.PHONY: web
web: ## Run the Next.js dev server
	pnpm --filter @hiringmap/web dev

.PHONY: lint
lint: ## Lint everything
	cd $(API) && $(UV) run ruff check . && $(UV) run ruff format --check .
	pnpm -r lint

.PHONY: fmt
fmt: ## Autoformat everything
	cd $(API) && $(UV) run ruff check --fix . && $(UV) run ruff format .

.PHONY: typecheck
typecheck: ## Typecheck everything
	cd $(API) && $(UV) run mypy .
	pnpm -r typecheck

.PHONY: test
test: ## Run all tests (backend needs `make up` first)
	cd $(API) && $(UV) run pytest
	pnpm -r test

.PHONY: check
check: lint typecheck test ## Everything CI runs

.PHONY: bootstrap
bootstrap: up install migrate seed ## Zero to running from a fresh clone
	@echo ""
	@echo "Ready. 'make api' and 'make web' in two terminals."
