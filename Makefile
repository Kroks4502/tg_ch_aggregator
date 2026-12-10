.DEFAULT_GOAL := help

COMPOSE := docker compose --env-file .env -f docker/docker-compose.dev.yml
UV_RUN := uv run --locked

.PHONY: help start stop create-session lint pre-commit test-forwarding test-forwarding-menu prepare-test-forwarding test-postgres test-integration check-test-backend

help:
	@printf '%s\n' \
	  'make start           Build and start the development stack' \
	  'make stop            Stop the development stack' \
	  'make create-session  Create the Telethon session interactively' \
	  'make lint            Run Ruff lint and format checks' \
	  'make pre-commit      Run all configured pre-commit hooks' \
	  'make prepare-test-forwarding  Configure the dedicated route in development PostgreSQL' \
	  'make test-forwarding          Run the live Telegram forwarding smoke tests' \
	  'make test-forwarding-menu     Test adding a source and checking a post in Telegram' \
	  'make test-integration         Run isolated PostgreSQL integration tests'

start:
	$(COMPOSE) up -d --build backend

stop:
	$(COMPOSE) stop

create-session:
	$(COMPOSE) run --rm --build create_sessions

lint:
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .

pre-commit:
	$(UV_RUN) pre-commit run --all-files

prepare-test-forwarding:
	POSTGRES_HOST=127.0.0.1 PYTHONPATH=src $(UV_RUN) --env-file .env python -m tests.smoke.telegram_route

check-test-backend:
	@test -n "$$($(COMPOSE) ps --status running --quiet backend)" || { echo "Start the development backend with make start."; exit 1; }

test-forwarding: check-test-backend
	POSTGRES_HOST=127.0.0.1 TEST_TELEGRAM_CHECK_ROUTE=1 $(UV_RUN) --env-file .env pytest tests/smoke/forwarding -m 'not telegram_menu'

test-forwarding-menu: check-test-backend
	POSTGRES_HOST=127.0.0.1 TEST_TELEGRAM_CHECK_ROUTE=1 $(UV_RUN) --env-file .env pytest tests/smoke/forwarding -m telegram_menu

test-postgres: test-integration

test-integration:
	$(UV_RUN) --env-file .env pytest tests/integration
