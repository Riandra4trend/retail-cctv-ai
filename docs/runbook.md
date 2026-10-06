# Operations runbook

## Service map

| Service | Port | Health | Notes |
| --- | --- | --- | --- |
| frontend (nginx) | 3000 | `GET /` | Proxies `/api/` (including WebSockets) to backend-api |
| backend-api | 8000 | `GET /api/v1/healthz`, `/api/v1/readyz` | Stateless apart from WebSocket fan-out; scale horizontally |
| backend-worker | – | logs, `ingest lag` metric | JetStream consumer, alert dispatcher, scheduler; scale for ingest throughput |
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

## Backups

- PostgreSQL: daily `pg_dump` plus WAL archiving. This is the source of truth for configuration and events.
- ClickHouse: `BACKUP DATABASE cctv TO S3(...)` weekly. Analytics can be rebuilt only from edge
  re-sends within the 7-day stream window.
- SeaweedFS: replicate the volume or back up the bucket. Respect the clip retention (90 days).
- Keycloak: realm export after changes (`kc.sh export --realm cctv`).

## Security checklist before go-live

- [ ] `CCTV_ENV=production`, `AUTH_MODE=oidc`, strong `CCTV_SECRET_KEY`, rotated demo tokens and passwords removed
- [ ] TLS on the web/API, Keycloak, NATS (edges connect over the internet) and S3
- [ ] NATS authorization with one user per store (see `infra/nats/nats.conf`)
- [ ] Keycloak: SSL required, demo users deleted, MFA for owner/admin roles
- [ ] Hosting region in Indonesia (or on-prem); DPIA signed off (`docs/privacy-dpia.md`)
- [ ] Retention settings reviewed with the client; audit log access limited to owner/admin
