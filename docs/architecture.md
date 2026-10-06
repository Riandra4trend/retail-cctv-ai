# Architecture — Store & Workforce Vision (PRD 1)

This document is the technical design for the PRD. Requirement IDs (`CV-FR-xx`) refer to the PRD;
`docs/prd-traceability.md` maps every requirement to code.

## 1. System overview

```
 STORE (one edge GPU box per store; raw video never leaves)                    CLOUD (Indonesian region or on-prem)
 ┌──────────────────────────────────────────────────────────────┐           ┌────────────────────────────────────────────────┐
 │ IP cameras ──RTSP──► MediaMTX (record 14 d, re-stream)       │           │  NATS JetStream  (stream CCTV_INGEST)          │
 │                         │                                    │  events,  │      │                                         │
 │                         ▼ 5–10 fps sampling                  │  metrics, │      ▼                                         │
 │  edge-agent                                                  │  blurred  │  backend-worker ── ingest ─► PostgreSQL+PostGIS │
 │   ingest → privacy masks → RF-DETR (batched GPU)             │  clips ──►│      │                      ClickHouse         │
 │   → ByteTrack → pose → employee/customer → activity          │  only     │      ├─ alert dispatcher ─► Telegram/WA/email/ │
 │   → zones / lines / occupancy / queue / dwell / heatmap      │           │      │                      webhook / in-app   │
 │   → RULES ENGINE (1 Hz) → events + 20 s blurred clips        │           │      ├─ scheduler (summaries, retention)       │
 │   → SQLite outbox (24 h buffer) → NATS / HTTPS               │           │      └─ LiteLLM ─► Gemini (aggregates only)    │
 │   ◄── config (HTTPS poll + NATS notify), commands (NATS) ────┼───────────┤  backend-api (FastAPI) ◄─► React web app       │
 └──────────────────────────────────────────────────────────────┘           │  Keycloak (OIDC)   SeaweedFS (S3: clips, plans)│
                                                                            └────────────────────────────────────────────────┘
```

| Component | Folder | Tech |
| --- | --- | --- |
| Shared contracts | `contracts/` | Pydantic v2 models: rules, edge config, edge→cloud messages, commands, geometry, schedules, demo scene |
| Edge agent | `edge/` | Python 3.12, OpenCV, NumPy/SciPy, ONNX Runtime/TensorRT, optional RF-DETR / PyTorch, nats-py, aiohttp, SQLite |
| Backend | `backend/` | FastAPI, SQLAlchemy 2 (async), Alembic, PostgreSQL+PostGIS, ClickHouse, NATS JetStream, SeaweedFS (S3), APScheduler, LiteLLM |
| Web app | `frontend/` | React + TypeScript (Vite), TanStack Query, react-router, i18next (Indonesian/English), Recharts, oidc-client-ts |
| ML | `ml/` | Training/export scripts: RF-DETR fine-tuning, SigLIP 2 role head, activity temporal classifier, OSNet export, pre-labeling, benchmarks, drift (MLflow, Evidently) |
| Infra | `infra/`, `docker-compose.yml` | MediaMTX, Keycloak realm, ClickHouse DDL, NATS config |

## 2. Key decisions

1. **Rules run on the edge.** The bandwidth/privacy NFR allows only events, metrics and blurred clips
   to leave the store, and alerts must keep working through internet outages. The edge evaluates rules
   at 1 Hz against its precise per-second state, cuts the clip from its local ring buffer and emits an
   event. The cloud persists events, runs the workflow and dispatches notifications. Rules are authored
   in the cloud and pushed to the edge in the config document.
2. **One contract package.** `contracts/cctv_contracts` defines every cross-process schema once. The
   backend validates rules with the same code the edge uses to evaluate them.
3. **Idempotent, at-least-once delivery.** The edge writes every outgoing message to a durable SQLite
   outbox first. A forwarder publishes to NATS JetStream (`Nats-Msg-Id` de-dup) or the HTTPS fallback,
   and uploads media. Events upsert by `event_id`; other messages de-duplicate by `msg_id`. When the uplink
   is down the outbox buffers 24 h (configurable). If it fills, metrics and heatmaps are dropped before
   events, and the drop count is reported.
4. **Gemini never sees video.** All LLM calls go through LiteLLM (rate limits, retries, fallback to
   `gemini-2.5-flash` on 429, caching) and only receive aggregated metrics or event JSON. Responses are
   validated with Pydantic. Gemini explains and drafts; it never decides alerts. Every LLM feature has a
   deterministic fallback: a template summary, a pattern-based rule parser, or a plain dashboard.
5. **Privacy by construction.** There is no face recognition. Privacy masks are applied before analysis
   and before frames enter the ring buffer. Heads and faces are blurred in every stored clip and snapshot,
   using pose head keypoints, the head box from the person box, and an optional face detector, so the
   system over-blurs rather than under-blurs. People are anonymous track IDs. Re-ID embeddings live only in
   memory for the current day. Every clip, snapshot or live view and every export is audit-logged.
   Workforce reports are aggregate-only unless the organization's HR policy enables individual views.
6. **Analytics store abstraction.** High-volume analytics (rollups, visits, segments, crossings,
   heatmaps, table sessions) go to ClickHouse in production. A SQL implementation on PostgreSQL/SQLite
   provides the same queries for small deployments and tests.

## 3. Edge agent

### 3.1 Pipeline (per tick, all cameras batched)

1. **Ingest** (CV-FR-01). One reader thread per camera holds only the newest frame and samples at the
   camera's `analysis_fps` (5–10). It reconnects with exponential backoff and reports fps, resolution,
   codec and last-frame time. Sources: `rtsp(s)://`, `http(s)://` (MJPEG), `file://` (looped) and `sim://`
   (synthetic demo scene).
2. **Privacy masks** (CV-FR-03). Masked polygons are filled before anything else touches the frame.
3. **Detection.** RF-DETR (fine-tuned classes: person, phone, cup, glass, plate, food, tray, bag,
   laptop, store packaging), batched across cameras. Backends are `rfdetr` (PyTorch), `onnx`
   (ONNX Runtime with TensorRT → CUDA → CPU providers) and `sim` (ground truth plus noise from the
   simulator).
4. **Tracking** (CV-FR-20). ByteTrack (two-stage association, Kalman filter) per camera; anonymous
   track IDs `"<camera-short>:<n>"`. PTZ cameras get camera-motion compensation (BoT-SORT style, ECC on
   downscaled frames).
5. **Pose.** Top-down 17-keypoint COCO skeleton (ONNX RTMPose/RF-DETR keypoint, or MediaPipe); a null
   backend degrades features gracefully.
6. **Employee vs customer** (CV-FR-21). Per-crop evidence comes from the SigLIP 2 embedding with a
   logistic head, or a uniform colour classifier as a fallback. The behind-counter/staff-only zone prior
   is fused in log-odds space and accumulated over the track's life. The label locks above
   `role_lock_confidence`. Manager corrections are `manual` and are never overridden.
7. **Activity** (CV-FR-30/31, 70/71). Features are built over a 3 s window of keypoints, box motion,
   floor speed and object proximity. An ONNX temporal classifier is used when present, otherwise a rule
   classifier. A hysteresis smoother changes state only after the new state persists 3 s. Each person
   has one primary state per second, with priority `using_phone > eating/drinking > working > queueing
   > walking > sitting > idle > standing`. For employees `outside_zone` replaces
   walking/standing/sitting/idle while they are outside their assigned zone.
8. **Phone use** (CV-FR-40/41/42). A phone box near a wrist keypoint with the head tilted toward it (or
   inside the upper body when there is no pose) gives a per-frame score. An episode tracker tolerates
   gaps up to `phone_gap_tolerance_seconds`. Phone-exempt zones (break rooms) and `device` zones (POS /
   order tablets) suppress detections.
9. **Zones and lines.** Zone membership uses the foot point with enter/exit hysteresis. Directional line
   crossing uses side change plus a segment-intersection check, confirmed over 2 frames. Crossings of
   lines in the same `counting_group` on different cameras within 2 s and 1 m on the floor (or matched
   by re-ID) count once (CV-FR-50).
10. **Store analytics.** Occupancy is computed per zone and per store (line balance, visible, or hybrid,
    with a daily reset; CV-FR-51). Visible people across calibrated cameras are de-duplicated by floor
    position. Queue length and wait use Little's law with a fallback to the median recent wait
    (CV-FR-64). Dwell visits merge re-entries within 3 s (CV-FR-61). Density comes from the floor area
    (CV-FR-62). Bottleneck uses grid cells with high density and low speed (CV-FR-63). Tables track
    occupied/vacant sessions (CV-FR-73). Heatmaps use floor grids of 0.5 m, or an image grid when the
    camera is uncalibrated (CV-FR-60).
11. **Employee zone assignment.** Identities are unknown, so an employee track is assigned to the work
    zone, among those with an active shift, where it spends `employee_assignment_seconds`. It is
    re-assigned after `employee_reassignment_seconds` in another active work zone. Unassigned employees
    never raise outside-zone alerts. Zone coverage (`staff_count` vs the shift's `required_staff`) is the
    robust complement for blind spots.
12. **Rules engine** (CV-FR-80/81). 1 Hz evaluation of `RuleDefinition`s over subjects (tracks, zones,
    store, cameras), with duration, grace and cooldown semantics from `cctv_contracts.rules`. Schedules
    follow opening hours, shifts (breaks excluded) or custom windows in the store's timezone. The
    condition evaluator is native (`compare`) or GoRules ZEN (`zen-engine`), selected by setting.
13. **Events and media** (CV-FR-83). On fire the edge emits `opened` with a new UUID. It writes a
    snapshot immediately, from the ring buffer with the subject box drawn and faces blurred, then writes
    a 20 s clip (10 s pre-roll and 10 s post-roll at analysis fps, H.264 MP4). Both are uploaded through
    the outbox, followed by `updated` (media ready) and `closed` (end, duration).
14. **Rollups.** Each minute the edge emits metric rollups (avg/min/max/last/sum per metric per zone
    and store). It also emits visits, activity segments, crossings, 15-minute heatmap grids, table
    sessions, and health every 30 s.

### 3.2 Other edge services

- **Config sync.** The edge polls `GET /api/v1/edge/config` every 30 s with `If-None-Match`, reloads
  immediately on a NATS `config_changed` command, caches the last valid config on disk, and hot-reloads
  cameras, zones and rules without a restart.
- **Commands.** On NATS request/reply the edge handles ping, live start/stop, ONVIF discovery, stream
  probe, snapshot, label correction, and resetting the camera reference.
- **Live view** (CV-FR-90). While a viewer is connected (renewed by a TTL) the edge publishes masked,
  optionally face-blurred, downscaled JPEG frames with overlay metadata (boxes, roles, states, zone
  counts) on core NATS. The backend relays them to browsers over WebSocket. The same stream is
  available on the LAN at `http://edge:8090/live/<camera_id>` as MJPEG.
- **Camera health** (CV-FR-05). The edge detects offline cameras (no frame for 10 s), a blocked lens (low
  edge density and low variance), a moved camera (ORB feature match against the reference frame,
  homography drift), low light (mean luma), and low fps.
- **Simulator** (`sim://`). It runs the demo café from `cctv_contracts.demo`, with employees on shifts,
  customers arriving on a time-of-day profile, queueing, ordering, sitting at tables and leaving, phone
  use and outside-zone episodes. It renders frames and provides ground-truth detections, so everything
  downstream runs unchanged.
- **Ops.** The edge exposes `/healthz` and Prometheus `/metrics`, and runs a nightly purge of re-ID
  embeddings.

## 4. Backend

- **API** (`backend-api`). REST under `/api/v1` plus WebSockets (`/api/v1/ws` realtime, `/api/v1/live/{camera}`).
  Auth is Keycloak OIDC JWTs, validated with JWKS. Authorization uses app-level role assignments
  scoped to org/region/store (CV-FR-100). A dev mode issues HS256 tokens and refuses to start in
  production.
- **Worker** (`backend-worker`). Runs the JetStream durable consumer for `cctv.ingest.>`, the alert
  dispatcher (retries with backoff, latency tracking), and the scheduler: daily/weekly Gemini summaries
  at store-local time, retention purges, stale-edge detection, KPI rollups, and dataset housekeeping.
- **Storage.** PostgreSQL holds org/config/events/workflow/audit/users, with PostGIS for floor geometry
  views used by PRD 2. ClickHouse holds analytics. SeaweedFS (S3 API) holds clips, snapshots and floor
  plans. Media is served through short-lived HMAC-signed URLs proxied by the API with Range support, and
  issuing a URL writes an audit entry.
- **Zone versioning** (CV-FR-14). Every geometry change closes the current `zone_versions` row
  (`valid_to`) and opens a new one. Analytics rows carry `zone_version`, so history keeps the geometry
  that was active at the time.
- **Retention** (CV-FR-102). Per-organization settings default to raw video 14 days (enforced on the
  edge/MediaMTX), event clips 90 days, structured events and analytics 13 months. A nightly job deletes
  expired S3 objects and rows.

## 5. Security and privacy controls

| Control | Where |
| --- | --- |
| No face recognition, anonymous tracks | edge perception (no face embeddings), contracts (track ids are opaque strings) |
| Privacy masks before analysis/storage | `edge_agent/media/privacy.py` |
| Faces blurred in every stored clip/snapshot | `edge_agent/media/blur.py` (head keypoints + head box + optional face detector) |
| Re-ID same-day, in memory, nightly purge | `edge_agent/perception/reid.py` |
| RBAC scoped to stores | `backend/app/auth/` |
| Audit of clip view / export / rule change / live view | `backend/app/services/audit.py` |
| Retention defaults per data type | `backend/app/services/retention.py` |
| Gemini privacy gate (aggregates only; no frames on any tier) | `backend/app/llm/` |
| Edge device tokens (hashed at rest), camera credentials encrypted at rest | `backend/app/services/secrets.py` |

## 6. Scale path (pilot → 500 stores)

The pilot is 2 stores × 12 cameras. The design target is 500 stores:
- Each edge box sends about 1 metrics message per minute, events on demand, health every 30 s, and a
  heatmap every 15 min. Ingest is therefore roughly 20–40 msg/s at 500 stores, well within one NATS
  node. JetStream gives horizontal consumer scaling (queue group).
- ClickHouse tables are `MergeTree`, partitioned by month and ordered by `(store_id, ts)`, with TTLs
  matching retention.
- The API is stateless apart from WebSocket fan-out. Live frames use NATS subjects per camera, so any
  API replica can relay them.
