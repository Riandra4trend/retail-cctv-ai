# Operations runbook

Deployment, hostnames and the Cloudflare setup are in [`operations/deployment.md`](operations/deployment.md);
log fields, levels and redaction are in [`operations/logging.md`](operations/logging.md).

## Service map

In `docker-compose.yml` every port below listens on 127.0.0.1 only, except MediaMTX RTSP 8554 and RTMP 1935,
which phones on the LAN publish to. A production host opens no port to the internet except SSH (and NATS when
edge boxes connect to it directly); browsers and edge boxes reach the API and Keycloak through a Cloudflare
Tunnel.

| Service | Port | Health | Notes |
| --- | --- | --- | --- |
| frontend (nginx) | 3000 | `GET /health` (status and version), `/healthz` | Proxies `/api/` (including WebSockets) to backend-api and refuses `/api/v1/metrics`. Production serves the web app from Cloudflare instead, with the same `/health` |
| backend-api | 8000 | `GET /health` (status and version), `/healthz`, `/readyz`, also under `/api/v1` | Stateless apart from WebSocket fan-out; scale horizontally |
| backend-worker | - | logs, `ingest lag` metric | JetStream consumer, alert dispatcher, scheduler; scale for ingest throughput |
| postgres (+PostGIS) | 5432 | `pg_isready` | Config, events, workflow, audit, users |
| clickhouse | 8123 | `/ping` | Analytics (rollups, visits, segments, crossings, heatmaps, tables) |
| nats (JetStream) | 4222 / 8222 | `/healthz` | Stream `CCTV_INGEST` (7 d max age, 2 h dedup window) |
| seaweedfs (S3) | 8333 | `/cluster/status` | Bucket `cctv-media`: clips, snapshots, floor plans, exports |
| keycloak | 8080 | `/health/ready` | Realm `cctv`, clients `cctv-web` (PKCE) and `cctv-api` (audience) |
| edge-agent (per store) | 8090 | `/healthz`, `/status`, `/metrics` | Rules engine, outbox (24 h buffer) |
| mediamtx (per store) | 8554 | API `:9997` | Recording 14 days; re-stream to the edge agent |

## Common incidents

### Store shows "edge offline"
1. On the edge box: `docker compose ps`, `curl localhost:8090/status`.
2. If the agent is healthy but offline, check the uplink and DNS from the box, then the NATS
   credentials (`EDGE_NATS_*`) and token (`EDGE_TOKEN`). A 401 in the logs means the token was rotated or revoked.
3. Nothing is lost while offline. The outbox buffers up to `buffer_max_hours` (24 h by default) and
   reports `outbox_depth` and `outbox_oldest_age_seconds`. When it is full it drops heatmaps, then metrics,
   then health, and events last (`outbox_dropped`).
4. Rules keep running offline, so alerts are delivered late once the uplink returns. Event `triggered_at`
   keeps the true time.

### Camera offline, blocked, moved or low light
- **Offline**: check the camera power, RTSP URL and credentials (Cameras → Test), and MediaMTX logs.
- **Blocked**: someone covered or sprayed the lens, or it points at a wall.
- **Moved**: re-check the view. If the move was intentional, redo the floor calibration, check the zones,
  then press **Reset reference**.
- **Low light**: fix the lighting. Detection quality drops below about 40 mean luma.

### Alerts are late (p95 > 10 s)
- Check `alert_latency_p95_ms` (Health page / KPIs) and the delivery `last_error`s on recent events.
- Telegram 429 means rate limited. The dispatcher honours `retry_after`; reduce rule noise with cooldowns.
- Check worker ingest lag. If it grows, scale `backend-worker` (JetStream consumers share work) and look at
  database load.

### Too many false alerts (precision < 85 %)
1. Events → filter `false_positive` → look for a pattern (camera, zone, time of day, rule).
2. Tune the rule (duration, grace, cooldown, scope, schedule) or `EdgeSettings` (phone/detection confidence,
   `role_lock_confidence`, `zone_prior_weight`).
3. Export the dataset (Admin → Dataset) and retrain (see `ml/README.md`).

### Gemini features unavailable
Summaries fall back to templates, NL rules to the deterministic parser, and chat to plain answers or
the dashboards. Check `CCTV_GEMINI_API_KEY`, the daily budget, and 429s in worker logs. Free-tier quotas
reset at midnight Pacific time (14:00–15:00 WIB).

### A user reports an error with a reference
The web app shows the request id of a failed server call as its reference. It sends its own `X-Request-ID` with
every API call; the API keeps that value (other callers get Cloudflare's `cf-ray` or a new id), returns it in the
`X-Request-ID` header and the `request_id` field of the error body, and writes it on every log line of that
request.

```sh
docker compose logs --no-log-prefix backend-api | grep '<reference>'
```

The matching line has the route template, status, duration and user id; an `internal_error` also has the
traceback, which never reaches the client.

### The web app says the service is unavailable
Work from the outside in: `curl -s https://retail.weaveward.com/api/v1/health` goes through the Worker and the
tunnel, the tunnel status is under Cloudflare Zero Trust, Networks, Tunnels, and on the host `docker compose ps`
and `curl -s localhost:8000/readyz` show which dependency is down.

## Backups

- PostgreSQL: daily `pg_dump` plus WAL archiving. This is the source of truth for configuration and events.
- ClickHouse: `BACKUP DATABASE cctv TO S3(...)` weekly. Analytics can be rebuilt only from edge
  re-sends within the 7-day stream window.
- SeaweedFS: replicate the volume or back up the bucket. Respect the clip retention (90 days).
- Keycloak: realm export after changes (`kc.sh export --realm cctv`).

## Hosting decision (UU PDP)

Not decided yet. The PRD requires hosting in an Indonesian region, and the client (the controller) decides
with counsel. [`privacy-dpia.md`](privacy-dpia.md), section 7, has the full comparison.

| Option | Data stored in | Fits the PRD as written |
| --- | --- | --- |
| A. Cloud VM in an Indonesian region (Jakarta) | Indonesia | Yes |
| B. On-premise server run by the client | Indonesia | Yes |
| C. DigitalOcean Droplet in Singapore (`sgp1`), the nearest DigitalOcean region | Singapore | No, unless counsel confirms a UU PDP Article 56 transfer basis and the PRD and DPIA are updated |

The stack, the Cloudflare Tunnel and the web app on Cloudflare are the same in all three
([`operations/deployment.md`](operations/deployment.md)). Decision: _option, decided by, date_

## Security checklist before go-live

These are blockers: nothing is exposed to the internet until every box is checked.
[`operations/deployment.md`](operations/deployment.md) has the steps.

- [ ] `CCTV_ENV=production`, `AUTH_MODE=oidc`, strong `CCTV_SECRET_KEY`, rotated demo tokens and passwords removed
- [ ] Every development secret rotated: `CCTV_SECRET_KEY`, `POSTGRES_PASSWORD`, `CLICKHOUSE_PASSWORD`, the S3 key pair in `.env` and in the `s3.json` mounted into SeaweedFS (the committed `infra/seaweedfs/s3.json` holds the development pair), `KEYCLOAK_ADMIN_PASSWORD`, `WEBHOOK_SECRET`, the NATS passwords; the demo profile and its edge tokens never run in production
- [ ] Only SSH (and NATS when edge boxes connect directly) open on the host; compose keeps every other port on 127.0.0.1
- [ ] TLS on the web/API, Keycloak, NATS (edges connect over the internet) and S3
- [ ] NATS authorization with one user per store and TLS (see `infra/nats/nats.conf`)
- [ ] Keycloak in production mode (`start`, public hostname, proxy headers, admin console not public): SSL required, demo users deleted, MFA for owner/admin roles
- [ ] `/metrics`, `/readyz` and the API docs (`/api/v1/docs`, `/api/v1/openapi.json`) not reachable from the internet
- [ ] Audit IPs come from `CF-Connecting-IP`, and uvicorn trusts forwarded headers only from the tunnel
- [ ] Hosting option recorded above; DPIA signed off (`docs/privacy-dpia.md`)
- [ ] Retention settings reviewed with the client; audit log access limited to owner/admin
