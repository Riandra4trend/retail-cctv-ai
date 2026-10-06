# Build context: the repository root (the backend depends on the shared ./contracts package).
#   docker build -f backend/Dockerfile -t cctv-backend .
# API:     docker run cctv-backend                      (entrypoint: migrations + uvicorn)
# Worker:  docker run cctv-backend worker               (python -m app.workers.main)
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app

WORKDIR /srv

COPY contracts/ /srv/contracts/
COPY backend/pyproject.toml /srv/backend/pyproject.toml
COPY backend/app/ /srv/backend/app/
RUN pip install /srv/contracts /srv/backend

COPY backend/alembic.ini /srv/backend/alembic.ini
COPY backend/migrations/ /srv/backend/migrations/
COPY backend/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh && mkdir -p /srv/backend/data && chown -R app:app /srv/backend/data

WORKDIR /srv/backend
USER app

ENV CCTV_ENV=production \
    CCTV_DB_AUTO_CREATE=false \
    CCTV_MIGRATE_ON_START=true \
    PORT=8000

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/healthz', timeout=4)" || exit 1

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["api"]
