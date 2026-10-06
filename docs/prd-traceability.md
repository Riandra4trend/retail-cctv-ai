# PRD traceability

Each PRD requirement is mapped to where it is implemented and how it is verified. Paths are relative to the repository root.
**E** = edge agent (`edge/edge_agent`), **B** = backend (`backend/app`), **W** = web app (`frontend/src`),
**C** = shared contracts (`contracts/cctv_contracts`), **M** = ML (`ml/`).

## A. Camera and site setup

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-01 RTSP / ONVIF, status, fps, resolution, last frame | P0 | E `ingest/source.py` (reconnect/backoff, fps), `ingest/onvif.py` (WS-Discovery), `ingest/probe.py`, `commands.py`; B `api/cameras.py`, `services/edge_commands.py`, health ingest → camera status; W `features/cameras/*` (Test / Discover) | edge + backend tests; camera list shows status |
| CV-FR-02 org → region → store → floor → camera | P0 | B `models/org.py`, `models/camera.py`, `api/org.py`; W `features/admin/StoresPage.tsx` | backend RBAC/setup tests |
| CV-FR-03 privacy masks (never analyzed or stored) | P0 | E `media/privacy.py` (applied before detection and buffering, detections in masks dropped); B `PUT /cameras/{id}/privacy-masks`; W camera detail → Privacy masks | edge privacy tests |
| CV-FR-04 floor calibration → homography (reused by PRD 2) | P0 | C `geometry.compute_homography` (normalized DLT, degeneracy checks); B `services/calibration.py` (RMSE, per-point error, warnings), PostGIS view for PRD 2; W calibration tab with projected grid | contracts geometry tests; backend calibration tests |
| CV-FR-05 camera health: offline, blocked, moved, low light | P1 | E `health/camera.py`; rule metrics `camera_*` (C `rules.py`), auto-created templates | edge health tests |

## B. Zone configuration

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-10 draw polygons, drag-to-edit vertices | P0 | W `components/editor/ShapeEditor.tsx`, `features/zones/*`; geometry validation mirrored in W `lib/geometry.ts` and C `geometry.validate_polygon` | W editor tests; B invalid_geometry tests |
| CV-FR-11 zone types | P0 | C `enums.ZoneType` (+ `break_room`, `device` for CV-FR-42) | contracts tests |
| CV-FR-12 work zone ↔ role ↔ shift schedule | P0 | C `schedule.py` (midnight crossing, breaks), `config.ShiftConfig`; B shifts API; E `analytics/assignment.py`; W Shifts page | contracts schedule tests; edge assignment tests |
| CV-FR-13 directional counting lines | P0 | E `analytics/lines.py` (side change + segment intersection, confirmation, re-cross guard) | edge line tests |
| CV-FR-14 zone versioning for historical analytics | P0 | B `models` Zone + ZoneVersion (`valid_from`/`valid_to`); every analytics row carries `zone_version` | backend zone tests |
| CV-FR-15 zone templates across stores | P1 | B `/zone-templates` (+ apply replace/append); W zone editor templates | backend tests |

## C. People detection, tracking and role

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-20 detect + track, anonymous IDs | P0 | E `perception/detector.py` (RF-DETR PyTorch / ONNX-TensorRT / sim), `perception/tracker.py` (ByteTrack; PTZ motion compensation) | edge tracker tests; M detector evaluation |
| CV-FR-21 employee vs customer (uniform + zone prior), confidence, manager correction | P0 | E `perception/role.py` (SigLIP 2 head / colour uniform, log-odds zone prior, label lock, manual override); B `POST /tracks/label` → edge command + dataset item; M `role_classifier/` | edge role tests; M head tests |
| CV-FR-22 same-day cross-camera re-ID by clothing | P1 | E `perception/reid.py` (OSNet ONNX / colour histogram; in-memory, purged nightly); M `reid/export_osnet.py` | edge tests |
| CV-FR-23 real-time counts per zone/store by role | P0 | E `analytics/occupancy.py`, `analytics/live_state.py`; B dashboard | edge occupancy tests |

## D. Employee activity

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-30 states incl. 3 s persistence | P0/P1 | E `perception/activity.py` (heuristic + ONNX temporal classifier, `ActivitySmoother`, priority, P1 gating), `perception/activity_features.py` (shared with M) | edge activity tests |
| CV-FR-31 "working" per role | P1 | E heuristic per role (zone + hands + equipment); M temporal model | edge tests |
| CV-FR-32 enter/leave assigned zone with duration | P0 | E `analytics/assignment.py` (assignment survives track fragments and ID swaps; stable anonymous identity keeps rule timers running), `analytics/segments.py` (`in_assigned_zone`), rule metric `outside_assigned_zone` | edge assignment/continuity tests; `e2e/` (fires across a forced ID swap) |
| CV-FR-33 per-shift timeline + aggregates | P0 | B `services/reports.py` (aggregate by shift/zone/day; anonymous timelines gated by HR policy); W workforce report | backend report tests |

## E. Phone use

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-40 phone near wrist + head tilt, continuous duration | P0 | E `perception/phone.py` (`score_phone`, `PhoneEpisodeTracker` with gap tolerance) | edge phone tests |
| CV-FR-41 event over threshold (default 3 min) | P0 | C template `employee_phone_use` (180 s); E `rules/engine.py` | edge rules tests |
| CV-FR-42 exempt zones and devices | P0 | E phone scoring ignores `device` zones and `phone_exempt`/`break_room` zones; shift breaks excluded by the schedule | edge phone tests |

## F. Counting and occupancy

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-50 entries/exits, de-duplicated across overlapping cameras | P0 | E `analytics/lines.py` `CrossingDeduplicator` (counting group + time + floor distance / re-ID / overlaps), track stitching at the line | edge tests; 65-min simulator accuracy test (entries −1.6 %, exits 0 %); `e2e/` direction check |
| CV-FR-51 current/peak occupancy, by area, % of capacity | P0 | E `analytics/occupancy.py` (line balance / visible / hybrid, daily reset, floor de-dup) | edge tests |
| CV-FR-52 15-min and hourly history | P0 | E per-minute rollups (`analytics/rollup.py`); B analytics `bucket=15m\|1h\|1d` in store-local time | backend analytics tests |

## G. Customer density and movement

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-60 floor heatmap by time range | P0 | E `analytics/heatmap.py` (floor grid 0.5 m / image grid); B `/analytics/heatmap`; W heatmap viewer | edge + backend tests |
| CV-FR-61 dwell median and p90 | P0 | E zone visits (merge gaps, min visit); B dwell queries | backend tests |
| CV-FR-62 crowded area (density > threshold for N min) | P0 | E `analytics/density.py`; rule metric `density` + template `crowded_area` | edge tests |
| CV-FR-63 bottleneck (density + low speed) | P1 | E `analytics/density.py` grid congestion; rule metric `bottleneck` | edge tests |
| CV-FR-64 queue length + estimated wait | P0 | E `analytics/queue.py` (Little's law, median fallback) | edge queue tests |

## H. Customer behaviour

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-70 sitting / standing / queueing | P0 | E `perception/activity.py` | edge tests |
| CV-FR-71 eating / drinking / carrying | P1 | E activity + `perception/objects.py` (behind `p1_activity_states`) | edge tests |
| CV-FR-72 outside food vs packaging catalog | P2 | E `perception/objects.py` (catalog embeddings; flag `outside_food_enabled`); M `role_classifier/build_packaging_catalog.py`; template disabled by default | edge tests |
| CV-FR-73 table occupancy and turnover | P1 | E `analytics/tables.py`; B `/analytics/tables` | edge + backend tests |

## I. Rules, events and alerts

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-80 visual rule builder + starter rules | P0/P2 | C `rules.py` (model, catalog, templates); W rule builder + template gallery; E `rules/engine.py` | contracts rule tests; edge engine tests |
| CV-FR-81 schedules tied to shifts / opening hours | P0 | C `schedule.py`; E engine schedule modes | contracts + edge tests |
| CV-FR-82 in-app, Telegram, WhatsApp, e-mail, webhook | P0/P1 | B `services/alerts/` (dispatcher retries, rate limits, latency, HMAC webhooks) | backend alert tests |
| CV-FR-83 event fields + blurred 20 s clip + snapshot | P0 | C `messages.EventPayload`; E `events/manager.py`, `media/ring_buffer.py`, `media/clips.py` (H.264 via ffmpeg / imageio-ffmpeg), `media/blur.py`; B media upload + signed streaming | edge clip/blur tests; backend ingest tests; `e2e/` (clip streamed with Range) |
| CV-FR-84 workflow new → ack → resolved / false positive, comments | P0 | C `EVENT_STATUS_TRANSITIONS`; B events API; W event detail | backend workflow tests |
| CV-FR-85 false positives → labelled dataset | P0 | B `services/dataset.py` (CVAT/COCO export); M `monitoring/pull_feedback.py` | backend tests |
| CV-FR-86 natural-language rules (Gemini, confirm first) | P1 | B `llm/nl_rules.py` (+ repair, Pydantic validation), `llm/fallback_parser.py`; W natural-language box | backend NL-rule tests |

## J. Dashboards, reports, Q&A

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-90 live view with overlays | P0 | E `live/relay.py` (masked, face-blurred JPEG + meta over NATS); B `/live/{camera}` WS relay; W live view canvas overlays | backend WS tests; W frame parser tests |
| CV-FR-91 store dashboard | P0 | E `LiveStateMessage` every 5 s; B `services/dashboard.py`, `/ws` push; W dashboard | backend tests |
| CV-FR-92 workforce report (aggregate default) | P0 | B `services/reports.py`; W workforce report | backend tests |
| CV-FR-93 customer report | P0 | B analytics + customer report; W customer report + heatmap | backend tests |
| CV-FR-94 multi-store comparison | P1 | B `/reports/comparison`; W comparison page | backend tests |
| CV-FR-95 daily / weekly Gemini summaries | P1 | B `llm/summaries.py` (template fallback), scheduler | backend tests |
| CV-FR-96 "Ask the store" with function calling | P1 | B `llm/chat.py` (RBAC-bound tools, fallback); W chat | backend tests |
| CV-FR-97 event search + clip replay | P0 | B `/events` filters + cursor; W events page | backend + W tests |

## K. Administration

| ID | Pri | Implementation | Verification |
| --- | --- | --- | --- |
| CV-FR-100 six roles scoped to stores | P0 | B `auth/permissions.py` (matrix from `docs/api.md` §1), scope resolution; W permission-aware UI | backend RBAC tests; W permission tests |
| CV-FR-101 audit of clip view / export / rule change | P0 | B `services/audit.py` (+ live view, snapshots, zones, users, retention) | backend tests |
| CV-FR-102 retention per data type | P0 | B `services/retention.py` + settings; MediaMTX `recordDeleteAfter: 336h` | backend tests |

## Non-functional requirements

| NFR | How it is met |
| --- | --- |
| Alert p95 ≤ 10 s | Rules run on the edge at 1 Hz. The event is published the instant the rule fires, with media following separately. The dispatcher records `latency_ms` per delivery, and KPIs report p95 |
| Live overlay ≤ 2 s | Edge publishes the frame and its metadata together, and the backend relays the latest frame only (drops stale frames for slow clients) |
| Person recall ≥ 95 %, phone P ≥ 85 % / R ≥ 75 % | `ml/detector/evaluate.py --enforce` gates releases. Pilot threshold tuning per `docs/runbook.md` |
| Occupancy error ≤ 10 % | Hybrid occupancy with floor de-duplication; simulator accuracy regression test |
| 99.5 % availability; 24 h local buffering | Edge SQLite outbox (priority-aware retention), config cache for offline start, reconnecting sources |
| Bandwidth: only events, metrics, blurred clips | Contracts `messages.py` carry no frames. Live view is opt-in, short-lived and audited |
| Scale: pilot 2 × 12 cameras; design for 500 stores | Batched GPU inference, NATS JetStream with horizontally scalable consumers, ClickHouse partitions/TTLs, stateless API |
| Privacy: aggregate unless HR policy allows | Org setting `hr_individual_reports` and permission `reports.workforce_individual`; anonymous daily keys |

## End-to-end evidence

`e2e/test_edge_to_backend.py` runs the real edge `Runtime` on the configuration served by a seeded
backend. Messages and media go through the edge's own outbox, forwarder and HTTP transport. Through
the public API it then checks:

- the edge config ETag/304 and token rejection;
- events for P0 rules with blurred clips and snapshots ready;
- in-app alert deliveries, signed clip streaming with Range, and audit entries for clip views;
- the workflow round trip (acknowledge, then mark false positive, which creates a dataset item);
- traffic with correct line direction, dwell, occupancy, floor heatmap, queues, the workforce aggregate, camera health and the dashboard.
