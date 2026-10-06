#!/bin/sh
# Entrypoint for the backend image.
#   api     (default) run migrations when CCTV_MIGRATE_ON_START=true, then uvicorn
#   worker  JetStream consumer + alert dispatcher + scheduler
#   cli ... any `python -m app.cli` command, e.g. `cli seed-demo --history-days 28`
set -eu

cmd="${1:-api}"
[ "$#" -gt 0 ] && shift

case "$cmd" in
  api)
    if [ "${CCTV_MIGRATE_ON_START:-false}" = "true" ]; then
      echo "running database migrations"
      alembic upgrade head
    fi
    exec uvicorn app.main:create_app --factory \
      --host 0.0.0.0 --port "${PORT:-8000}" \
      --proxy-headers --forwarded-allow-ips "*" \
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
