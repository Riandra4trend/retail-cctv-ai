# Logging

## Where logs go

In production every service writes newline-delimited JSON to stdout and nothing else. No process opens a
connection to a log service, and that is deliberate.

A process that ships its own logs owns delivery: retries, buffering, and what to do when the log service is
down. The platform already solves that. It reads stdout for every container, keeps reading while the
application is busy, and does not lose the last lines when the process dies, whereas an application that posts
its own logs tends to drop exactly the lines written during the incident you are investigating. So collection
is the platform's job: Docker's `json-file` driver (the edge-box compose file rotates it at 5 files of 50 MB),
or Vector, Fluent Bit, Grafana Alloy or a hosted agent reading the container output.

| Process | `service` | Output |
| --- | --- | --- |
| API | `cctv-api` | stdout of `backend-api` |
| Worker | `cctv-worker` | stdout of `backend-worker` |
| CLI and migrations | `cctv-cli`, `cctv-migrate` | stdout |
| Edge agent (`run`) | `cctv-edge` | stdout of the edge container. The interactive commands (`simulate`, `probe`, `discover`, `benchmark`) print their result on stdout, so their readable logs go to stderr |
| Cloudflare Worker | `retail-cctv-web-gateway` | Workers Logs (`observability` in `frontend/wrangler.jsonc`, query strings redacted), live with `npm --prefix frontend exec -- wrangler tail` |
| nginx in the web image | `retail-cctv-web` | stdout of `frontend`: one JSON line per request (`event` `http_request`) with the path but never the query string, and media tokens masked |
| Browser | `retail-cctv-web-client` | The browser console only; the web app sends no logs anywhere |
| Keycloak, PostgreSQL, ClickHouse, NATS, SeaweedFS, MediaMTX | | Their own formats on their containers' stdout |

JSON is the default in production and readable text everywhere else. The images set `CCTV_LOG_JSON=true` and
the edge agent's `run` always writes JSON; `docker-compose.yml` sets `CCTV_LOG_JSON` from `LOG_JSON`, which
defaults to `true`, and a local `make api` writes text.

## Line schema

The API, worker, CLI and edge agent share one schema (`contracts/cctv_contracts/logs.py`):

```json
{"ts": "2026-10-12T08:15:02.123Z", "level": "info", "service": "cctv-api", "version": "0.2.0", "env": "production", "logger": "app.access", "msg": "GET /api/v1/stores/{store_id}/dashboard 200", "method": "GET", "route": "/api/v1/stores/{store_id}/dashboard", "status": 200, "duration_ms": 41.7, "request_id": "5f0c2b8e-...", "user_id": "..."}
```

`ts` is UTC with milliseconds, `level` is lower case, and `service`, `version` (the root `package.json`) and
`env` are on every line. Everything passed as `extra=` becomes a field of its own, so write
`log.warning("camera reconnect failed", extra={"camera_id": camera_id})` rather than formatting values into the
message. A traceback goes in `exc`, and a line that the throttle let through after holding others back carries
the count in `suppressed`.

The Worker, nginx and the browser use the same keys with an event name in place of `logger` and `msg`:
`{"ts", "level", "event", "service", "version", "env", "request_id", ...}`, with events such as `api_request`,
`api_path_denied`, `api_origin_unreachable` and `http_request`.

## Request ids

One id follows a request from the browser to the database and back:

1. The web app sends `X-Request-ID` with every API call
2. The Worker keeps it, or uses Cloudflare's `cf-ray` when there is none, and logs it as `request_id`
3. The API keeps it (or `cf-ray`, or a new id), binds it to every log line written while the request runs, and
   returns it in the `X-Request-ID` header and in the `request_id` field of every error body
4. The web app shows it as the reference of a server error, which is what a user quotes to support

The API writes one access line per request with the route template, never the raw path or query string, plus
the status, the duration and the user or edge device id. Probe and metrics routes are logged at `debug`, and a
5xx at `warning`. uvicorn's own access log is off for the same reason: it prints raw paths, and browsers send
the WebSocket token in the query string.

## Level

`LOG_LEVEL` accepts the stdlib and pino names (`trace`, `debug`, `info`, `warn`, `error`, `fatal`). Unset, it is
`info` in production and `debug` everywhere else. The API also reads `CCTV_LOG_LEVEL` and the edge agent
`EDGE_LOG_LEVEL`; `docker-compose.yml` passes `LOG_LEVEL` to both, and `.env.example` sets it to `INFO`. The Worker
reads its `LOG_LEVEL` variable and the browser build `VITE_LOG_LEVEL`, with the same defaults. Raise the level
to `debug` in production only briefly: the access lines alone are one per request.

## Redaction

Logs that stay on one machine are one thing; logs shipped to a service other people can read are another. So
before a line is written, each service masks what is most likely to carry a secret or personal data, in the
message, in every field (nested values included) and in tracebacks:

| What | API, worker, CLI | Edge agent | Worker, browser |
| --- | --- | --- | --- |
| Values of fields named like `password`, `token`, `secret`, `api_key`, `credentials`, `private_key`, `access_key`, `connection_string`, `database_url`, `dsn`, `authorization`, `cookie` | Masked | Masked | Masked |
| Credentials inside URLs (`rtsp://user:pass@...`, `nats://token@...`) | Masked, host and port kept | Masked, host and port kept | Masked |
| Bearer and basic credentials, `key=value` secrets | Masked | Masked | Masked |
| JWTs, cookies, edge device tokens, Telegram bot tokens, Google API keys | Masked | The configured secrets are masked wherever they appear | JWTs masked |
| E-mail addresses and phone numbers (`+62...`, `08...`) | Masked | Not handled there | Masked |
| SQL bound parameters | Never logged: the engine runs with `hide_parameters=True` | | Masked if present |
| Query strings and media capability tokens | Access lines use route templates; `redact_url` drops query strings | | Query strings and `/media/stream/<token>` masked |

The Python services write `***` (`***@***` for an e-mail); the Worker and the browser write `[redacted]`,
`[email]` and `[phone]`. An unexpected exception keeps its cause for the log while the client receives only the
`internal_error` envelope and the request id.

Redaction is not a substitute for not logging a secret. It covers the patterns known to carry one, and a new
field with a new name is covered only when its name or its content matches.

## Repeating failures

A dependency that is down must not produce a line per frame or per retry. Hot loops (the pipeline tick, camera
reads, live relay, the WebSocket hub, the alert dispatcher, the ingest consumer, the database ping) log through
`ThrottledLogger`: the first failure for a key goes out at once, repeats within 60 seconds are counted, and the
next line carries `suppressed`. The Worker and the browser throttle repeats for 30 seconds the same way.

## What is not here

No shipping configuration: pick the collector when the host is chosen ([deployment.md](deployment.md)). The
API exposes Prometheus metrics at `/metrics`, which must stay private: the Worker, nginx and the tunnel rules
refuse it, and protecting it in the API itself is on the go-live checklist. There is no tracing yet;
OpenTelemetry is the vendor-neutral way in when it is needed.
