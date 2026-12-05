#!/bin/sh
# Entrypoint for the backend image.
#   api     (default) run migrations when CCTV_MIGRATE_ON_START=true, then uvicorn
#   worker  JetStream consumer + alert dispatcher + scheduler
#   cli ... any `python -m app.cli` command, e.g. `cli seed-demo --history-days 28`
# Logs: every process writes JSON lines to stdout (CCTV_LOG_JSON=true in the image), alembic included.
# uvicorn's own access log is off: it prints raw paths with query strings, and the app writes one
# access line per request with the route template, status, duration and request id instead.
set -eu

cmd="${1:-api}"
[ "$#" -gt 0 ] && shift

case "$cmd" in
  api)
    if [ "${CCTV_MIGRATE_ON_START:-false}" = "true" ]; then
      alembic upgrade head
    fi
    exec uvicorn app.main:create_app --factory \
      --host 0.0.0.0 --port "${PORT:-8000}" \
      --proxy-headers --forwarded-allow-ips "*" \
      --no-access-log \
      --workers "${UVICORN_WORKERS:-1}" "$@"
    ;;
  worker)
    exec python -m app.workers.main "$@"
    ;;
  cli)
    exec python -m app.cli "$@"
    ;;
  *)
    exec "$cmd" "$@"
    ;;
esac
