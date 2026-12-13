# SQLSense developer commands. `make dev` is the one-command start.
SHELL := /bin/bash
VENV  := .venv
PY    := $(VENV)/bin/python
export PYTHONPATH := $(CURDIR)

.PHONY: help setup models db migrate dev api web test test-live check-models eval clean-db

help:  ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

$(PY):
	uv venv -q -p 3.12 $(VENV)

setup: $(PY)  ## install pinned backend + frontend deps
	VIRTUAL_ENV=$(VENV) uv pip install -q -r backend/requirements-dev.txt
	cd frontend && npm ci --silent
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example: add an LLM API key")
	@$(MAKE) --no-print-directory models

models: $(PY)  ## save the embedding model to models/ (once; the API never downloads it)
	$(PY) tools/fetch_model.py

db:  ## start Postgres (docker compose) and wait until healthy
	docker compose up -d --wait postgres

migrate:  ## apply database migrations
	cd backend && ../$(PY) -m alembic upgrade head

api:  ## run the API with reload on :8000
	$(PY) -m uvicorn backend.main:app --reload --port 8000

web:  ## run the frontend on :5173
	cd frontend && npm run dev

dev: setup db migrate  ## everything: deps, DB, migrations, API and frontend
	@trap 'kill 0' INT TERM; $(MAKE) --no-print-directory api & $(MAKE) --no-print-directory web & wait

test:  ## run the test suite (fake LLM; needs Postgres from `make db`)
	$(PY) -m pytest -q

test-live:  ## run tests that call real LLM providers
	$(PY) -m pytest -q -m live

check-models:  ## verify config.yaml model names against the live provider APIs
	$(PY) tools/check_models.py

eval:  ## NL->SQL eval on the configured LLMs (real API calls; scratch DB sqlsense_eval, results in evals/results/)
	$(PY) evals/run_eval.py
