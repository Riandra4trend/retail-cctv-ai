# Developer shortcuts. GNU make from the repository root (Git Bash on Windows). `make help` lists every target.
PY ?= python
ifeq ($(OS),Windows_NT)
  VENV_BIN = Scripts
else
  VENV_BIN = bin
endif

EDGE_PY = edge/.venv/$(VENV_BIN)/python
BACKEND_PY = backend/.venv/$(VENV_BIN)/python
ROOT_PY = .venv/$(VENV_BIN)/python
WEB = npm --prefix frontend
RUFF ?= $(ROOT_PY) -m ruff
PY_PACKAGES = contracts edge backend ml e2e
PY_PATHSPEC = $(foreach pkg,$(PY_PACKAGES),'$(pkg)/*.py')
LINT_BASE ?= origin/main
CHANGED_PY = $(shell { git diff --name-only --diff-filter=ACMR $$(git merge-base $(LINT_BASE) HEAD 2>/dev/null || echo HEAD) -- $(PY_PATHSPEC); git ls-files --others --exclude-standard -- $(PY_PATHSPEC); } 2>/dev/null | sort -u)

APP_VERSION := $(shell node -p "require('./package.json').version" 2>/dev/null)
export APP_VERSION

.PHONY: help version setup setup-python setup-web check lint lint-py lint-web lint-all typecheck \
	test test-unit test-contracts test-edge test-backend test-ml test-web test-frontend test-e2e \
	api seed web simulate openapi up demo down logs deploy-web deploy-web-check clean

help: ## List the available targets
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-16s %s\n", $$1, $$2}'

version: ## Print the version every component reports (root package.json)
	@echo $(APP_VERSION)

setup: setup-python setup-web ## Create the Python venvs, install the web app and the git hooks

setup-python: ## Edge, backend and root venvs (the root one runs e2e and ruff)
	$(PY) -m venv edge/.venv
	$(EDGE_PY) -m pip install -q -e ./contracts -e "./edge[test]"
	$(PY) -m venv backend/.venv
	$(BACKEND_PY) -m pip install -q -e ./contracts -e "./backend[test]"
	$(PY) -m venv .venv
	$(ROOT_PY) -m pip install -q -e ./contracts -e "./backend[test]" -e "./edge[test]" -r requirements-dev.txt

setup-web: ## Web app dependencies, and the root tooling whose install sets up the lefthook git hooks
	npm install
	$(WEB) install

check: lint typecheck ## The static checks the pre-push hook and CI run

lint: lint-py lint-web ## Ruff and Biome on what they cover today

lint-py: ## Ruff on the Python files changed since LINT_BASE (origin/main), so the older backlog does not block
	@files="$(CHANGED_PY)"; \
	if [ -n "$$files" ]; then $(RUFF) check $$files; else echo "lint-py: no Python files changed since $(LINT_BASE)"; fi

lint-web: ## Biome on the web files listed in frontend/biome.json
	$(WEB) run lint

lint-all: ## Ruff on every Python package, including the findings that predate the linter
	$(RUFF) check $(PY_PACKAGES)

typecheck: ## Strict TypeScript check of the web app
	$(WEB) run typecheck

test: test-contracts test-edge test-backend test-frontend test-ml test-e2e ## Every suite as CI runs it (no GPU, slow runs deselected)

test-unit: test-contracts test-edge test-backend test-ml test-web ## The quick suites the pre-push hook runs (no e2e, no web build)

test-contracts: ## Shared contracts
	$(EDGE_PY) -m pytest -q contracts

test-edge: ## Edge agent (the 65 minute accuracy run is marked slow and deselected)
	$(EDGE_PY) -m pytest -q edge

test-backend: ## Cloud API and worker
	$(BACKEND_PY) -m pytest -q backend

test-ml: ## ML pipeline helpers
	$(EDGE_PY) -m pytest -q ml/tests

test-web: ## Web app unit tests
	$(WEB) run test

test-frontend: ## Web app typecheck, unit tests and production build
	$(WEB) run typecheck
	$(WEB) run test
	$(WEB) run build

test-e2e: ## Real edge pipeline feeding the real backend (about 4 min)
	$(ROOT_PY) -m pytest -q e2e

api: ## API on :8000 with SQLite and the dev login (run make seed first)
	CCTV_AUTH_MODE=dev $(BACKEND_PY) -m uvicorn app.main:create_app --factory --port 8000

seed: ## Demo stores and 7 days of history in the local SQLite database
	$(BACKEND_PY) -m app.cli seed-demo --history-days 7

web: ## Web app dev server on :5173, proxying /api to :8000
	$(WEB) run dev

simulate: ## 30 simulated minutes of the demo cafe through the edge pipeline, without Docker
	$(EDGE_PY) -m edge_agent simulate --minutes 30 --speed 0 --store kemang --data-dir edge/data/simulate --out data/sim.jsonl --force-anomalies

openapi: ## Export docs/openapi.json from the API
	$(BACKEND_PY) -m app.cli export-openapi docs/openapi.json

up: ## Cloud stack in Docker, without demo data
	docker compose up -d --build

demo: ## Cloud stack, demo data and two simulated stores in Docker
	docker compose --profile demo up -d --build

down: ## Stop every compose profile
	docker compose --profile demo --profile edge --profile edge-file --profile ml down

logs: ## Follow the API, worker and Kemang edge logs
	docker compose logs -f --tail=100 backend-api backend-worker edge-kemang

deploy-web: ## Build the web app and deploy it to Cloudflare (retail.weaveward.com)
	$(WEB) run deploy

deploy-web-check: ## Build the web app and dry-run the Cloudflare deploy
	$(WEB) run deploy:check

clean: ## Remove the simulator output and the web build
	rm -rf data/sim.jsonl frontend/dist
