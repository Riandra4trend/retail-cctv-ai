# Developer shortcuts (GNU make; on Windows run from Git Bash).
PY ?= python
ifeq ($(OS),Windows_NT)
  VENV_BIN = Scripts
else
  VENV_BIN = bin
endif

.PHONY: help setup test test-contracts test-edge test-backend test-frontend test-ml test-e2e up demo down logs simulate openapi clean

help:
	@echo "setup          create venvs and install all packages (contracts, edge, backend, frontend, e2e)"
	@echo "test           run every test suite (test-e2e: real edge pipeline -> backend, ~4 min)"
	@echo "demo           docker compose: cloud stack + demo data + 2 simulated stores"
	@echo "up / down      docker compose cloud stack only / stop everything"
	@echo "simulate       run the edge pipeline on the demo cafe for 30 simulated minutes (no Docker)"
	@echo "openapi        export docs/openapi.json"

setup:
	$(PY) -m venv edge/.venv && edge/.venv/$(VENV_BIN)/python -m pip install -q -e ./contracts -e "./edge[test]"
	$(PY) -m venv backend/.venv && backend/.venv/$(VENV_BIN)/python -m pip install -q -e ./contracts -e "./backend[test]"
	$(PY) -m venv .venv && .venv/$(VENV_BIN)/python -m pip install -q -e ./contracts -e "./backend[test]" -e "./edge[test]"
	cd frontend && npm install

test: test-contracts test-edge test-backend test-frontend test-ml test-e2e

test-contracts:
	cd contracts && ../edge/.venv/$(VENV_BIN)/python -m pytest -q

test-edge:
	cd edge && .venv/$(VENV_BIN)/python -m pytest -q

test-backend:
	cd backend && .venv/$(VENV_BIN)/python -m pytest -q

test-frontend:
	cd frontend && npm run typecheck && npm run test && npm run build

test-ml:
	cd ml && ../edge/.venv/$(VENV_BIN)/python -m pytest -q tests

test-e2e:
	.venv/$(VENV_BIN)/python -m pytest -q e2e

up:
	docker compose up -d --build

demo:
	docker compose --profile demo up -d --build

down:
	docker compose --profile demo --profile edge --profile ml down

logs:
	docker compose logs -f --tail=100 backend-api backend-worker edge-kemang

simulate:
	cd edge && .venv/$(VENV_BIN)/python -m edge_agent simulate --minutes 30 --speed 0 --store kemang --out ../data/sim.jsonl --force-anomalies

openapi:
	cd backend && .venv/$(VENV_BIN)/python -m app.cli export-openapi ../docs/openapi.json

clean:
	rm -rf data/sim.jsonl frontend/dist
