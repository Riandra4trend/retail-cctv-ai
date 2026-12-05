# Retail CCTV AI: cloud backend

FastAPI backend for PRD 1 (Store & Workforce Vision). It persists the events, metrics and media that
edge boxes produce, runs the event workflow, dispatches alerts, serves analytics, reports, dashboards
and live view, and provides the Gemini features (summaries, natural-language rules, chat) with
deterministic fallbacks. The binding REST/WebSocket contract is `../docs/api.md`; additions are listed in
[`API_CHANGES.md`](API_CHANGES.md); notes for the shared contracts are in
[`CONTRACT_NOTES.md`](CONTRACT_NOTES.md).

## Layout

```
app/
  main.py            create_app() factory + lifespan (DB, storage, analytics, NATS, WS hub, optional workers)
  config.py          settings (CCTV_* environment variables)
  context.py         process-wide service container (API and worker)
  db.py, models/     SQLAlchemy 2 async ORM (Uuid, JSON->JSONB on PostgreSQL, UTCDateTime)
  schemas/           Pydantic API models (docs/api.md shapes)
  auth/              OIDC (Keycloak JWKS) + dev tokens, provisioning, role/permission matrix, scopes
  api/               routers: auth, org, cameras, zones+shifts, rules, events, realtime (dashboard, /ws,
                     /live), analytics, reports (+summaries, chat), admin, health+dataset, edge, infra
  services/          ingest, edge_config, edge_commands, bus (NATS), storage (S3/local), media_tokens,
                     secrets, audit, dashboard, analytics_service, reports, retention, dataset,
                     live (relay), ws_hub, alerts/ (planner, dispatcher, channels), analytics/ (SQL and
                     ClickHouse stores)
  llm/               gateway (LiteLLM router, budget, cache, privacy gate), summaries, nl_rules,
                     fallback_parser, chat, prompts
  workers/           worker process: JetStream consumer, alert dispatcher, scheduler jobs
  seed/              demo seeder (+ generated floor plan)
  cli.py             seed-demo | create-admin | export-openapi | migrate
migrations/          Alembic (async env; 0001_initial incl. PostGIS view + SQL analytics tables)
tests/               pytest suite (SQLite + local storage + SQL analytics + fake NATS + mocked LLM)
```

## Quick start (development, SQLite)

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -e ../contracts -e ".[test]"     # Linux/macOS: .venv/bin/python
.venv/Scripts/python -m app.cli seed-demo --history-days 28           # demo org, 2 stores, 28 days of history
.venv/Scripts/python -m uvicorn app.main:create_app --factory --reload --port 8000
```

With the defaults (`CCTV_AUTH_MODE=dev`, SQLite under `backend/data/`, local media storage, SQL analytics,
no NATS) the API is fully usable: log in with `POST /api/v1/auth/dev-login {"email": "owner@demo.local"}`.
Demo users (also in the Keycloak realm): `owner@demo.local`, `area.manager@demo.local`,
`manager.kemang@demo.local`, `manager.senopati@demo.local`, `hr@demo.local`, `analyst@demo.local`,
`admin@demo.local`. Interactive docs: `http://localhost:8000/api/v1/docs`.

The worker (ingest consumer, alert dispatcher, scheduler) runs with
`python -m app.workers.main`, or inside the API process with `CCTV_RUN_WORKERS_IN_API=true`.

## Docker

Build context is the repository root (the backend installs `../contracts`):

```bash
docker build -f backend/Dockerfile -t cctv-backend .
docker run cctv-backend                     # API: alembic upgrade head (CCTV_MIGRATE_ON_START=true) + uvicorn :8000
docker run cctv-backend worker              # python -m app.workers.main
docker run cctv-backend python -m app.cli seed-demo --history-days 28
```

`/health` (`{status, version}`: the root `package.json` version, or `APP_VERSION` in images),
`/healthz` (liveness), `/readyz` (database, storage, analytics; NATS reported but optional) and
`/metrics` (Prometheus) are served at the root.

Every response carries `X-Request-ID` (taken from the request's `X-Request-ID` or Cloudflare's
`cf-ray`, otherwise generated); error envelopes repeat it as `error.request_id`, and every log line
written for the request has it as `request_id`. Logs are JSON lines on stdout in production
(`ts`, `level`, `service`, `version`, `env`, `logger`, `msg` plus fields) and readable text in
development. Credentials, tokens, cookies, e-mail addresses, phone numbers and SQL parameters are
masked; uvicorn's access log is replaced by one line per request with the route template.

## Commands

| Command | Purpose |
| --- | --- |
| `python -m app.cli migrate [revision]` | `alembic upgrade head` (same as `alembic upgrade head` in `backend/`) |
| `python -m app.cli seed-demo [--history-days N] [--reset]` | Demo org "Kopi Senja Group", region, both pilot stores (floors with generated plans, 3 `sim://` cameras each with calibration, zones, shifts, rules, edge devices with the demo tokens), demo users and N days of synthetic history (per-minute rollups, visits, segments, crossings, heatmaps, tables, events with alert deliveries, template summaries, manual counts). Idempotent; existing cameras and zones keep their web-app edits (e.g. a demo camera switched to a real CCTV or phone), only `--reset` restores them. |
| `python -m app.cli create-admin --email you@x.com` | Owner at organization scope (creates the bootstrap org if none) |
| `python -m app.cli export-openapi [path]` | Writes the OpenAPI document (default `../docs/openapi.json`) |

## Tests

```bash
.venv/Scripts/python -m pytest -q
```

SQLite (one file per test), local storage, SQL analytics, an in-process fake NATS bus (scriptable edge
replies), mocked LiteLLM (`LLMGateway._acompletion`) and `respx` for Telegram/webhooks/JWKS. Analytics
tests run on a demo database seeded once per session with a fixed clock.

## Configuration

Every setting is an environment variable with the `CCTV_` prefix (a `.env` file in `backend/` is read too).
Empty strings are treated as "unset" for optional values.

| Variable | Default | Notes |
| --- | --- | --- |
| `CCTV_ENV` | `development` | `production` refuses dev auth and the default secret |
| `CCTV_LOG_LEVEL` (or `LOG_LEVEL`) / `CCTV_LOG_JSON` | `info` in production, `debug` elsewhere / on in production | stdlib or pino level names (`warn`, `fatal`); the image sets `CCTV_LOG_JSON=true` |
| `APP_VERSION` | `dev` | version reported by `/health` and log lines when no root `package.json` is present (pass `--build-arg APP_VERSION=...` to `docker build`) |
| `CCTV_SECRET_KEY` | dev value | master secret: Fernet key (camera URLs, channel secrets), media-token HMAC, dev JWT key |
| `CCTV_DATABASE_URL` | `sqlite+aiosqlite:///backend/data/cctv.db` | `postgresql+asyncpg://...`; plain `postgresql://` / `sqlite:///` are converted |
| `CCTV_DB_AUTO_CREATE` | `true` | `create_all` on startup for SQLite (Docker image sets `false`; use migrations) |
| `CCTV_MIGRATE_ON_START` | `false` (`true` in the image) | entrypoint runs `alembic upgrade head` before uvicorn |
| `CCTV_CORS_ORIGINS` | `http://localhost:5173,http://localhost:3000` | comma-separated or JSON list |
| `CCTV_PUBLIC_WEB_URL` | `http://localhost:5173` | deep links in Telegram/e-mail (`<url>/events/<id>`) |
| `CCTV_PUBLIC_BASE_URL` | empty | public API base; signed media URLs are relative when empty |
| `CCTV_AUTH_MODE` | `dev` | `oidc` or `dev` |
| `CCTV_DEV_JWT_SECRET` | derived | HS256 key for dev tokens |
| `CCTV_OIDC_ISSUER` | - | browser-facing issuer (`iss`), e.g. `http://localhost:8080/realms/cctv` |
| `CCTV_OIDC_JWKS_URL` | - | in-cluster JWKS URL, e.g. `http://keycloak:8080/realms/cctv/protocol/openid-connect/certs` |
| `CCTV_OIDC_AUDIENCE` | - | required in `aud` or `azp` when set |
| `CCTV_OIDC_CLIENT_ID` | `cctv-web` | returned by `/auth/config` |
| `CCTV_BOOTSTRAP_ADMIN_EMAIL` / `CCTV_BOOTSTRAP_ORG_NAME` | - / `My Organization` | first login becomes org owner (org created if missing) |
| `CCTV_NATS_URL` | empty | e.g. `nats://nats:4222`; empty = no NATS (commands answer 503) |
| `CCTV_NATS_USER` / `CCTV_NATS_PASSWORD` / `CCTV_NATS_TOKEN` | - | optional NATS auth |
| `CCTV_STORAGE_BACKEND` | `local` | `s3` (SeaweedFS) or `local` |
| `CCTV_STORAGE_LOCAL_PATH` | `backend/data/media` | local backend only |
| `CCTV_S3_ENDPOINT` / `CCTV_S3_REGION` / `CCTV_S3_BUCKET` | - / `us-east-1` / `cctv-media` | bucket is created when missing |
| `CCTV_S3_ACCESS_KEY` / `CCTV_S3_SECRET_KEY` | - | |
| `CCTV_ANALYTICS_BACKEND` | `sql` | `clickhouse` in production |
| `CCTV_CLICKHOUSE_URL` | - | e.g. `http://clickhouse:8123` (`https` = TLS; user/password/db may be embedded) |
| `CCTV_CLICKHOUSE_USER` / `_PASSWORD` / `_DATABASE` | `default` / - / `cctv` | DDL is applied idempotently at startup |
| `CCTV_GEMINI_API_KEY` | empty | no key = template summaries, rule parser, deterministic chat |
| `CCTV_LLM_MODEL_SUMMARY` / `_RULES` / `_CHAT` / `_FALLBACK` | `gemini/gemini-3.5-flash-lite` / `gemini/gemini-3.8-flash` / `gemini/gemini-3.8-flash` / `gemini/gemini-2.5-flash` | LiteLLM model ids |
| `CCTV_LLM_RPM` / `CCTV_LLM_DAILY_REQUEST_BUDGET` / `CCTV_LLM_CACHE_TTL_SECONDS` | `10` / `500` / `21600` | quota protection |
| `CCTV_LLM_USER_RATE_PER_MINUTE` | `20` | per-user limit for chat / NL rules / summary generation (429) |
| `CCTV_TELEGRAM_BOT_TOKEN` | - | Telegram alerts |
| `CCTV_WHATSAPP_TOKEN` / `CCTV_WHATSAPP_PHONE_NUMBER_ID` / `CCTV_WHATSAPP_TEMPLATE_NAME` | - / - / `cctv_alert` | WhatsApp Cloud API template |
| `CCTV_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_FROM` / `_STARTTLS` / `_SSL` | - / 587 / - / - / `cctv-alerts@localhost` / true / false | e-mail alerts |
| `CCTV_WEBHOOK_SECRET` | derived | default HMAC secret for webhooks without a channel secret |
| `CCTV_ALERT_MAX_ATTEMPTS` / `CCTV_ALERT_RATE_LIMIT_PER_MINUTE` | `5` / `20` | dispatcher |
| `CCTV_RUN_WORKERS_IN_API` | `false` | run consumer + dispatcher + scheduler inside the API |
| `CCTV_EDGE_OFFLINE_AFTER_SECONDS` | `90` | edge status / stale-edge job |
| `CCTV_CONFIG_CHANGED_DEBOUNCE_SECONDS` | `2` | debounce for `config_changed` |
| `CCTV_FEATURE_OUTSIDE_FOOD` | `false` | P2 feature flag default |
| `CCTV_DEMO_EDGE_TOKEN_KEMANG` / `_SENOPATI` | dev tokens | demo edge device tokens used by `seed-demo` |

## Architecture notes

* **Ingest** (`services/ingest.py`) is shared by the JetStream consumer (`cctv.ingest.>`, durable
  `backend-ingest`, ack after commit, `max_deliver` 10 with backoff, poison → `ingest_failures` + ack) and
  `POST /edge/ingest` (per-item validation; rejected items do not fail the batch). Events upsert by
  `event_id` with precedence opened < updated < closed (closed never regresses, media never goes back
  from ready); other kinds are de-duplicated by `msg_id` in the same transaction as the SQL analytics
  rows (ClickHouse inserts use `insert_deduplication_token`). The first sight of an event creates alert
  deliveries (rule actions; target or store/org default channels; unknown rule → in-app only) and in-app
  notifications for users with `events.view`, then pushes realtime messages after commit.
* **Alerts** (`services/alerts/`): pending deliveries are leased and sent by the dispatcher (5 attempts,
  backoff 2^n s ≤ 5 min, Telegram `retry_after`, per-target rate limit); `latency_ms = sent_at −
  triggered_at`. Channels: in-app, Telegram (HTML + deep link, never media), WhatsApp template, SMTP,
  signed webhooks (`X-CCTV-Signature: sha256=HMAC(secret, "<ts>.<body>")`, `X-CCTV-Timestamp`).
* **Edge config** (`services/edge_config.py`) builds `EdgeConfig` from the DB (enabled cameras with
  decrypted URLs, active zones' current versions with floor projection, shifts, applicable enabled
  rules, settings = defaults ← org ← store overrides); `ETag`/304 by content hash; writes schedule a
  debounced `config_changed` command.
* **Analytics** go through `services/analytics/base.py` (`AnalyticsStore`): `sql_store.py` aggregates to
  15-minute buckets in SQL and finishes store-local hour/day bucketing in Python (DST safe);
  `clickhouse_store.py` uses `toTimeZone` bucketing and `quantilesExactInclusive`. The ClickHouse DDL is
  mirrored in `infra/clickhouse/init/001_schema.sql` (a test keeps them in sync).
* **Realtime**: `/ws` fan-out goes through core NATS `cctv.app.events` when available (every API replica
  delivers to its clients), in-process otherwise; dashboards are pushed every 5 s. `/live/{camera}`
  relays JPEG frames from `cctv.live.<store>.<camera>` with per-camera ref-counting, `live_start` renewal
  every 10 s, latest-frame-only delivery for slow clients and `live_stop` when the last viewer leaves.
* **LLM**: every call goes through `llm/gateway.py` (LiteLLM router with fallback to gemini-2.5-flash,
  retries, rpm, token bucket, persisted daily budget, DB cache, privacy gate refusing media/base64).
  Never used on ingest/real-time paths; every feature has a deterministic fallback.
* **Privacy & security**: RBAC scoped to org/region/store; audit log for clip/snapshot/live views,
  exports and configuration changes; camera URLs and channel secrets encrypted at rest (Fernet), edge
  tokens stored as SHA-256 hashes; short-lived HMAC media tokens with Range streaming; workforce reports
  aggregate-only, individual timelines gated by permission + org HR policy with anonymous keys.
* **Retention** (`services/retention.py`, nightly): structured events (+ media), event clips (event kept,
  media marked expired), analytics, audit log, dataset per org settings; plus msg_id dedupe rows (7 d),
  expired LLM cache, dead letters (30 d) and exports (1 d).

## Known limitations

* No real NATS/ClickHouse/SeaweedFS/Keycloak in the test suite: those adapters are exercised through
  fakes (fake bus, fake ClickHouse client, local storage, locally generated JWKS).
* Gemini is mocked in tests; live prompts/latency against the real API are not verified here.
* Dashboard pushes are computed per API replica (fine for the pilot scale; a shared cache would avoid
  duplicate work at 500 stores).
