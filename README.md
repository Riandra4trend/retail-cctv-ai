# Store & Workforce Vision — Retail/Café CCTV AI (PRD 1)

This system turns a store's existing CCTV into a live event stream: working zones, phone use, occupancy,
queues and customer movement, with configurable rules and alerts in under 10 seconds. Perception runs on one
edge GPU box per store, and raw video never leaves the premises. The cloud platform handles events and alert
workflow, analytics, reports, administration, and Gemini summaries/chat built only from aggregated metrics.

Indonesian and English UI · no face recognition · faces blurred in every stored clip · aggregate-first workforce reporting.

```
 store edge box (per store)                                   cloud
 cameras ─RTSP─► MediaMTX (14-day recording)                  NATS JetStream ─► worker ─► PostgreSQL/PostGIS
                    │ 5–10 fps                                       │             │      ClickHouse
                    ▼                                                │             ├─► Telegram / WhatsApp / e-mail / webhook / in-app
 edge-agent: masks → RF-DETR → ByteTrack → pose → role →             │             └─► Gemini via LiteLLM (aggregates only)
             activity/phone → zones/lines/occupancy/queue →    events, metrics,     FastAPI ◄──► React web app (Keycloak SSO)
             RULES (1 Hz) → events + blurred 20 s clips ───► blurred clips only ──► SeaweedFS (S3)
             SQLite outbox (24 h offline buffer)
```

## Quick start (demo, no cameras or GPU needed)

Requires Docker Desktop (or Docker Engine + Compose v2).

```bash
cp .env.example .env
docker compose --profile demo up -d --build
```

| URL | What |
| --- | --- |
| http://localhost:3000 | Web app. Sign in with `owner@demo.local` / `demo1234` (also `area.manager@`, `manager.kemang@`, `manager.senopati@`, `hr@`, `analyst@`, `admin@` — each shows a different role) |
| http://localhost:8000/docs | API (OpenAPI UI) |
| http://localhost:8080 | Keycloak admin (`admin` / `admin`) |
| http://localhost:8090/status | Edge agent of the Kemang demo store |

The demo seeds two pilot stores (Kemang, Senopati) with floors, calibrated cameras, zones, shifts, starter
rules and 28 days of history. It also starts two **simulated edge boxes**. They render a synthetic café from
`contracts/cctv_contracts/demo.py`, with employees on shifts and customers who queue, order, sit and leave, plus
occasional phone use and absences. Every frame goes through the full perception, rules and event pipeline, so
live view, alerts, clips, dashboards and reports all work without real cameras.

Without Keycloak: set `AUTH_MODE=dev` in `.env` to get one-click demo logins.

## Repository map

| Path | What |
| --- | --- |
| [`docs/PRD.md`](docs/PRD.md) | The product requirements |
| [`docs/architecture.md`](docs/architecture.md) | System design and key decisions |
| [`docs/api.md`](docs/api.md) · [`docs/openapi.json`](docs/openapi.json) | REST/WebSocket contract |
| [`docs/prd-traceability.md`](docs/prd-traceability.md) | Every CV-FR requirement and NFR → code and tests |
| [`docs/privacy-dpia.md`](docs/privacy-dpia.md) | UU PDP privacy controls, DPIA template, monitoring policy, signage |
| [`docs/camera-placement-guide.md`](docs/camera-placement-guide.md) · [`docs/runbook.md`](docs/runbook.md) | Site audit / operations |
| [`contracts/`](contracts) | Shared Python package: rule model and semantics, edge config, edge→cloud messages, commands, geometry/homography, schedules, demo scene |
| [`edge/`](edge) | Edge agent: ingest, privacy masks, detection, tracking, pose, role, activity, phone, analytics, rules engine, clips, outbox, live view, health, simulator |
| [`backend/`](backend) | FastAPI API + worker: auth/RBAC, setup, rules, ingest, events workflow, alerts, analytics (ClickHouse/SQL), reports, LLM features, retention, audit |
| [`frontend/`](frontend) | React web app: dashboard, live view, events, cameras/calibration/masks, zone editor, shifts, rule builder, reports, chat, admin |
| [`ml/`](ml) | Training/export: RF-DETR, SigLIP 2 role head, activity classifier, OSNet, pre-labeling, benchmark, drift |
| [`e2e/`](e2e) | End-to-end test: the real edge pipeline feeding the real backend |
| [`infra/`](infra) · [`deploy/edge-box/`](deploy/edge-box) | Compose services config; production edge-box stack |

## Development

```bash
make setup          # venvs for edge and backend (+ contracts), npm install for the web app
make test           # contracts, edge, backend, ML and web app test suites
make simulate       # 30 simulated minutes of the demo café through the edge pipeline (no Docker)
```

Individual components (Windows paths shown; use `bin/` on Linux/macOS):

```bash
# backend API on :8000 with SQLite and dev login
cd backend && .venv/Scripts/python -m app.cli seed-demo --history-days 7
CCTV_AUTH_MODE=dev .venv/Scripts/python -m uvicorn app.main:create_app --factory --port 8000

# web app on :5173 (proxies /api to :8000)
cd frontend && npm run dev

# edge simulation without a backend (writes every outgoing message as JSONL)
cd edge && .venv/Scripts/python -m edge_agent simulate --minutes 10 --force-anomalies --out ../data/sim.jsonl

# end-to-end: edge pipeline → backend
.venv/Scripts/python -m pytest e2e -q
```

## Verification status

| Suite | Result | What it covers |
| --- | --- | --- |
| `contracts` | 67 passed | Rule semantics, geometry/homography, schedules (midnight, breaks, time zones), messages, demo scene |
| `edge` | 209 passed | Every pipeline stage. Includes a 65-minute simulator accuracy test (entries −1.6 %, exits 0 %, occupancy mean error 6 %, no false "camera moved") |
| `backend` | 140 passed | Every endpoint in `docs/api.md`, RBAC matrix, ingest idempotency, alerts, analytics, reports, LLM fallbacks, retention, WebSockets |
| `frontend` | 407 passed, typecheck and build clean | Logic, editors, i18n parity (id/en), and a smoke test of all 27 pages in both languages |
| `ml` | 16 passed (1 skipped without scikit-learn) | Detection metrics + PRD gates, leakage-free splits, dataset conversion, activity windows |
| `e2e` | 1 passed (~2 min) | The real edge pipeline on the backend-served config: events with blurred clips, alerts, signed streaming, audit, workflow, analytics |

Cross-component checks were also run:
- all 106 endpoints the web app calls exist in the backend's OpenAPI;
- 67 response types match field for field;
- every environment variable in the compose files is recognized by the backend and edge settings.

**Not yet verified:**
- Docker images have not been built or run here, because Docker was unavailable on the build machine.
- Nothing has been run against real cameras, NATS, ClickHouse, SeaweedFS, Keycloak or Gemini; the tests use fakes or local substitutes.
- The ML training scripts have not been executed, since that needs pilot data and a GPU.
- The accuracy figures come from the simulator. Real-footage accuracy is established in pilot weeks 1–4 with `ml/detector/evaluate.py --enforce`.

## Going to production

1. **Cloud.** Run `docker-compose.yml` without the `demo` profile in an Indonesian region or on-premise.
   Set `CCTV_ENV=production`, a strong `CCTV_SECRET_KEY`, real Keycloak users, and TLS. Then work through the
   checklist in [`docs/runbook.md`](docs/runbook.md).
2. **Per store.**
   - Audit cameras with [`docs/camera-placement-guide.md`](docs/camera-placement-guide.md).
   - Register the edge box in the web app (Admin → Stores → Edge devices) to get its device token.
   - Deploy [`deploy/edge-box`](deploy/edge-box) on the GPU box with the models from `ml/` (see `models/README.md`).
3. **Weeks 1–4.** Record and label pilot data, fine-tune the models (`ml/README.md`), and run the week-2 sizing
   benchmark (`ml/benchmark`).
4. **Pilot.** Tune rule durations, cooldowns and confidence thresholds until P0 alert precision is ≥ 85 %
   (Reports → Pilot KPIs tracks every PRD goal).

## How the PRD guarantees are met

- **Alerts ≤ 10 s p95.** Rules run on the edge at 1 Hz, and an event is sent the moment its rule fires. The
  dispatcher measures delivery latency for every alert.
- **24 h offline.** The edge keeps working from its cached config and buffers everything in a durable SQLite
  outbox. Delivery is idempotent (`event_id` upserts, `msg_id` de-duplication).
- **Only events, metrics and blurred clips leave the store.** Privacy masks are applied before analysis, and
  heads/faces are blurred before any clip or snapshot is written. Live view is opt-in, short-lived and audit-logged.
- **Gemini never sees video.** A privacy gate in the LLM gateway blocks binary payloads, and every LLM feature
  has a deterministic fallback for when the quota runs out.
- **Fair workforce reporting.** Reports are aggregate by default. Individual timelines need both the HR policy
  setting and the dedicated permission, and use anonymous daily keys.
