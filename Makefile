.DEFAULT_GOAL := help

COMPOSE := docker compose --env-file .env -f docker/docker-compose.dev.yml
UV_RUN := uv run --locked

.PHONY: help start stop create-session lint pre-commit test-forwarding

help:
	@printf '%s\n' \
	  'make start           Build and start the development stack' \
	  'make stop            Stop the development stack' \
	  'make create-session  Create the Telethon session interactively' \
	  'make lint            Run Ruff lint and format checks' \
	  'make pre-commit      Run all configured pre-commit hooks' \
	  'make test-forwarding Run the Telegram forwarding integration tests'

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

test-forwarding:
	$(UV_RUN) --env-file .env pytest tests/integration/forwarding
