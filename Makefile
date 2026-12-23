# Developer commands. Python runs through uv; the database is the compose `db` service.
SHELL := /bin/bash
DATABASE_URL ?= postgres://durable:durable@localhost:55434/durable

.DEFAULT_GOAL := help
.PHONY: help setup db-up db-down test lint format web-install web-typecheck web-build ci bootstrap api worker requirements bench e2e up down logs

help: ## Show this list
	@awk 'BEGIN {FS = ":.*## "} /^[a-z-]+:.*## / {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

setup: ## Create .env with generated secrets if missing, then install Python and web dependencies
	python3 scripts/make_env.py
	uv sync --locked
	npm --prefix web ci --no-audit --no-fund

db-up: ## Start only the PostgreSQL container, published on 127.0.0.1:55434
	docker compose up -d --wait db

db-down: ## Stop the whole compose stack (data is kept in the pgdata volume)
	docker compose down

test: ## Run the Python test suite against DATABASE_URL (default: the compose db)
	DATABASE_URL=$(DATABASE_URL) uv run pytest

lint: ## Ruff lint and format check for the Python code
	uv run ruff check .
	uv run ruff format --check .

format: ## Apply ruff formatting and safe lint fixes
	uv run ruff format .
	uv run ruff check --fix .

web-install: ## Install web dependencies from the lockfile
	npm --prefix web ci --no-audit --no-fund

web-typecheck: ## TypeScript check of the web app
	npm --prefix web run typecheck

web-build: ## Type-check and build the web app into web/dist
	npm --prefix web run build

ci: lint test web-typecheck web-build ## What the CI workflow runs, in the same order

bench: ## Measure throughput and claim latency with 1, 4 and 8 worker processes (stop the compose workers first)
	mkdir -p bench-results
	set -a; [ -f .env ] && . ./.env; set +a; DATABASE_URL=$(DATABASE_URL) uv run python backend/manage.py bench --workers 1 4 8 --runs 500 --repeats 3 --json bench-results/bench.json --markdown bench-results/bench.md

e2e: ## End-to-end check through the running web proxy on 127.0.0.1:8080 (run `make up` first)
	uv run python scripts/e2e.py

up: ## Build and start the whole stack: db, migrate, api, two workers and web
	docker compose up -d --build --wait

down: ## Stop the stack
	docker compose down

bootstrap: ## Migrate and seed the database with demo data (reads .env; uses DATABASE_URL)
	set -a; [ -f .env ] && . ./.env; set +a; DATABASE_URL=$(DATABASE_URL) uv run python backend/manage.py bootstrap --demo-applications 24

api: ## Run the Django development server on 127.0.0.1:8000 (needs db-up and bootstrap)
	set -a; [ -f .env ] && . ./.env; set +a; DATABASE_URL=$(DATABASE_URL) uv run python backend/manage.py runserver 127.0.0.1:8000

worker: ## Run one worker process in the foreground; Ctrl-C finishes the current attempt, then exits
	set -a; [ -f .env ] && . ./.env; set +a; DATABASE_URL=$(DATABASE_URL) uv run python backend/manage.py worker

requirements: ## Regenerate requirements.txt, which the Vercel Python function installs, from uv.lock
	uv export --locked --no-dev --no-hashes --no-emit-project --format requirements-txt -o requirements.txt

logs: ## Follow the logs of the running stack
	docker compose logs -f --tail=100
