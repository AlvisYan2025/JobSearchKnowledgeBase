.DEFAULT_GOAL := help
.PHONY: help install fmt lint typecheck test test-unit test-integration check \
        run migrate migration up down logs image bootstrap

help: ## Show this help
	@awk 'BEGIN {FS = ":.*##"} /^[a-zA-Z_-]+:.*##/ {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Install dependencies into .venv
	uv sync

fmt: ## Format code and apply safe lint fixes
	uv run ruff format .
	uv run ruff check --fix .

lint: ## Lint and check formatting
	uv run ruff check .
	uv run ruff format --check .

typecheck: ## Static type check
	uv run mypy

test: ## Run all tests (integration tests need Docker running)
	uv run pytest

test-unit: ## Run unit tests only (no Docker needed)
	uv run pytest tests/unit

test-integration: ## Run integration tests (needs Docker running)
	uv run pytest tests/integration

check: lint typecheck test ## Everything CI runs

run: ## Run the API on the host with auto-reload (needs Postgres, e.g. `docker compose up -d postgres`)
	uv run jobkb serve --reload

migrate: ## Apply database migrations to the configured database
	uv run alembic upgrade head

migration: ## Generate a migration from model changes: make migration m="add widgets"
	@test -n "$(m)" || (echo 'usage: make migration m="describe the change"' && exit 1)
	uv run alembic revision --autogenerate -m "$(m)"

up: ## Build and start the local stack in Docker
	docker compose up --build --detach --wait

down: ## Stop the local stack (data volumes are kept)
	docker compose down

logs: ## Follow API logs
	docker compose logs --follow api

image: ## Build the container image
	docker build --file docker/Dockerfile --tag jobkb:local .

bootstrap: ## Create the first user and owner API key in the Docker stack: make bootstrap email=you@example.com
	@test -n "$(email)" || (echo 'usage: make bootstrap email=you@example.com' && exit 1)
	docker compose exec api jobkb bootstrap --email "$(email)"
