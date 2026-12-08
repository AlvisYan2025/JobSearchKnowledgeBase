.DEFAULT_GOAL := help
.PHONY: help install fmt lint typecheck test test-unit check run up down logs image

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

test: ## Run all tests
	uv run pytest

test-unit: ## Run unit tests only (no Docker needed)
	uv run pytest tests/unit

check: lint typecheck test ## Everything CI runs

run: ## Run the API on the host with auto-reload
	uv run jobkb serve --reload

up: ## Build and start the local stack in Docker
	docker compose up --build --detach --wait

down: ## Stop the local stack (data volumes are kept)
	docker compose down

logs: ## Follow API logs
	docker compose logs --follow api

image: ## Build the container image
	docker build --file docker/Dockerfile --tag jobkb:local .
