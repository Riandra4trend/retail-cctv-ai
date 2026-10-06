#!/usr/bin/env bash
# Run every test suite (contracts, edge, backend, ML, frontend). Works in Git Bash on Windows.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ "${OS:-}" == "Windows_NT" ]]; then BIN=Scripts; else BIN=bin; fi
status=0

run() {
  local name="$1"; shift
  echo "=== $name ==="
  if "$@"; then echo "--- $name: OK"; else echo "--- $name: FAILED"; status=1; fi
}

run contracts bash -c "cd '$ROOT/contracts' && '$ROOT/edge/.venv/$BIN/python' -m pytest -q"
run edge      bash -c "cd '$ROOT/edge' && .venv/$BIN/python -m pytest -q"
run backend   bash -c "cd '$ROOT/backend' && .venv/$BIN/python -m pytest -q"
run ml        bash -c "cd '$ROOT/ml' && '$ROOT/edge/.venv/$BIN/python' -m pytest -q tests"
run frontend  bash -c "cd '$ROOT/frontend' && npm run typecheck && npm run test && npm run build"
run e2e       bash -c "cd '$ROOT' && .venv/$BIN/python -m pytest -q e2e"

exit $status
