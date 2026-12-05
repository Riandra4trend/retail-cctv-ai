# PRD 1: Store & Workforce Vision (Retail/Café CCTV AI)

Oct 4, 2026 · @Binabola

## Overview

The MVP turns a store's existing CCTV into a live event stream covering working zones, phone use, occupancy and customer movement, with configurable rules and alerts in under 10 seconds. It runs on one edge GPU box per store, so raw video never leaves the premises. Its floor-mapped events are also the live input for PRD 2 (Spatial Digital Twin).

### Problem and goals

Managers have many cameras but only watch them manually, so staffing, queue and layout decisions rely on gut feel. The product must make the footage answer operational questions without anyone watching it.

| Goal | Target at end of pilot |
| --- | --- |
| Reduce manual CCTV watching | -70% manager hours spent on live monitoring |
| Trustworthy alerts | ≥85% of P0 alerts confirmed valid by managers |
| Fast reaction | p95 alert latency ≤10 s from event start to notification |
| Accurate traffic data | Daily entry count within ±5% of manual count |
| Better staffing decisions | Queue wait time -15% in pilot stores after 8 weeks |

Non-goals for MVP: face recognition or identifying people by name, theft and shoplifting detection, audio analysis, payroll or HR-system integration.

### Personas

| Persona | Main need | Key screens |
| --- | --- | --- |
| Store manager | Know what needs attention now; fix staffing during rush | Live view, alerts, store dashboard |
| Area manager | Compare 10–30 stores; spot outliers | Multi-store dashboard, weekly report |
| HR / operations lead | Fair, aggregate view of zone coverage and idle time | Workforce report, policy settings |
| Business owner | Traffic, peak hours, layout effectiveness | Customer analytics, monthly summary |
| System admin | Connect cameras, manage access, keep it running | Camera setup, zones, users, health |

Conventions: requirement IDs CV-FR-xx; priority P0 = MVP must-have, P1 = next release, P2 = later; money in IDR; Indonesian and English UI.

## Functional requirements

### A. Camera and site setup

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-01 | Add a camera by RTSP URL or ONVIF discovery; show online status, fps, resolution and last-frame time | P0 |
| CV-FR-02 | Organize as organization → region → store → floor → camera | P0 |
| CV-FR-03 | Privacy masks: draw regions that are never analyzed or stored (toilet doors, POS screens) | P0 |
| CV-FR-04 | Floor calibration: click 4+ points on the camera frame and match them to a floor plan, producing a homography reused by PRD 2 | P0 |
| CV-FR-05 | Camera health alerts: offline, blocked lens, moved camera (scene drift), low light | P1 |

### B. Zone configuration

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-10 | Draw polygon zones directly on the camera frame, with drag-to-edit vertices | P0 |
| CV-FR-11 | Zone types: work zone, counter, queue, seating, entrance line, staff-only, restricted | P0 |
| CV-FR-12 | Assign a work zone to a role and a shift schedule (for example "Bar, barista, 07:00–15:00") | P0 |
| CV-FR-13 | Directional counting lines for entry and exit | P0 |
| CV-FR-14 | Zones are versioned, so historical analytics keep the zone geometry that was active at the time | P0 |
| CV-FR-15 | Copy zone templates to stores with the same layout, then adjust per camera | P1 |

### C. People detection, tracking and role

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-20 | Detect and track every person with an anonymous track ID per camera | P0 |
| CV-FR-21 | Classify each track as employee or customer using a uniform classifier plus a behind-counter zone prior, with confidence; managers can correct a label | P0 |
| CV-FR-22 | Re-identify the same person across cameras within one day by appearance (clothing), never by face | P1 |
| CV-FR-23 | Count people per zone and per store in real time, split by employee and customer | P0 |

### D. Employee activity detection

Each employee track gets one activity state per second, smoothed so a state must persist at least 3 s before it changes.

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-30 | States: working, walking, standing, sitting, idle, eating, using phone, outside assigned zone | P0 for walking, standing, sitting, using phone, outside zone; P1 for working, idle, eating |
| CV-FR-31 | "Working" is defined per role as a rule over zone, pose and nearby objects (for example barista = hands active within the bar zone near equipment) | P1 |
| CV-FR-32 | Enter / leave assigned zone events with duration outside the zone | P0 |
| CV-FR-33 | Per-shift activity timeline per anonymous employee track, plus aggregate percentages by zone and shift | P0 |

### E. Phone-usage detection

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-40 | Detect phone in hand (phone near a wrist keypoint, head tilted toward it) and measure continuous duration | P0 |
| CV-FR-41 | Create an event when duration exceeds a configurable threshold (default 3 min) | P0 |
| CV-FR-42 | Exempt zones (break room) and devices (POS tablet, order tablet) | P0 |

### F. People counting and occupancy

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-50 | Entry and exit counts by line crossing, de-duplicated across overlapping cameras | P0 |
| CV-FR-51 | Current occupancy, peak occupancy and occupancy by area, as count and as % of configured capacity | P0 |
| CV-FR-52 | 15-minute and hourly traffic history | P0 |

### G. Customer density and movement

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-60 | Movement heatmap projected onto the floor plan, by time range | P0 |
| CV-FR-61 | Dwell time per zone (median and p90) | P0 |
| CV-FR-62 | Crowded-area detection: density above threshold for longer than N minutes | P0 |
| CV-FR-63 | Bottleneck detection: high density combined with low walking speed at the same spot | P1 |
| CV-FR-64 | Queue length and estimated wait time per queue zone | P0 |

### H. Customer behavior

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-70 | Customer states: sitting, standing, queueing | P0 |
| CV-FR-71 | Customer states: eating, drinking, carrying food, carrying drinks | P1 |
| CV-FR-72 | Outside-food detection: food or drink packaging that does not match the store's own cups and packaging catalog | P2 |
| CV-FR-73 | Table occupancy and table turnover time | P1 |

### I. Rules, events and alerts

A rule = subject + metric + operator + threshold + duration + schedule + scope + severity + cooldown + actions.

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-80 | Visual rule builder with the four starter rules: outside zone >5 min, phone use >3 min, occupancy >80%, outside food detected | P0 (first three), P2 (outside food) |
| CV-FR-81 | Rule schedules tied to shifts and store opening hours | P0 |
| CV-FR-82 | Alert channels: in-app, WhatsApp Business API, Telegram, email, webhook | P0 in-app and Telegram; P1 others |
| CV-FR-83 | Each event stores type, store, camera, zone, track, start, end, duration, confidence, a blurred 20 s clip and a snapshot | P0 |
| CV-FR-84 | Event workflow: new → acknowledged → resolved or marked false positive, with comments | P0 |
| CV-FR-85 | False-positive marks feed a labeled dataset for retraining | P0 |
| CV-FR-86 | Natural-language rule creation: Gemini turns a sentence into rule JSON that the user confirms before saving | P1 |

### J. Dashboards, reports and Q&A

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-90 | Live view: camera grid with boxes, zones and activity labels overlaid | P0 |
| CV-FR-91 | Store dashboard: occupancy now, entries today, queue length, open alerts, staff zone coverage % | P0 |
| CV-FR-92 | Workforce report: zone coverage, idle %, phone minutes, by shift and zone (aggregate by default) | P0 |
| CV-FR-93 | Customer report: traffic by hour, dwell, heatmap, peak days | P0 |
| CV-FR-94 | Multi-store comparison and ranking for area managers | P1 |
| CV-FR-95 | Daily and weekly narrative summary written by Gemini from aggregated metrics JSON | P1 |
| CV-FR-96 | "Ask the store" chat: Gemini calls the metrics API via function calling ("Jam berapa paling ramai minggu ini?") | P1 |
| CV-FR-97 | Event search by type, time, zone and camera, with clip replay | P0 |

### K. Administration

| ID | Requirement | Priority |
| --- | --- | --- |
| CV-FR-100 | Roles: Owner, Area Manager, Store Manager, HR Viewer, Analyst, Admin, each scoped to stores | P0 |
| CV-FR-101 | Audit log of every clip view, export and rule change | P0 |
| CV-FR-102 | Retention settings per data type, defaulting to the privacy policy below | P0 |

## AI pipeline, platform and Gemini policy

Open-source models do all perception on the edge box; Gemini only reads aggregated metrics and event JSON, never video frames.

### Model stack

| Stage | Open-source choice | License | How it is used |
| --- | --- | --- | --- |
| Camera ingest | MediaMTX, FFmpeg / GStreamer | MIT, LGPL | RTSP/ONVIF pull; 5–10 fps sampling per camera; full-rate recording kept separately |
| Detection | RF-DETR Small/Medium, fine-tuned | Apache 2.0 | Classes: person, phone, cup, glass, plate, food, tray, bag, laptop, store packaging |
| Tracking | ByteTrack (Roboflow Trackers) | Apache 2.0 | Fixed cameras; BoT-SORT only for PTZ cameras |
| Zones and counting | supervision PolygonZone, LineZone | MIT | Zone membership, line crossings, heatmaps |
| Employee vs customer | SigLIP 2 crop embedding + small classifier | Apache 2.0 | Trained on each brand's uniform; combined with zone prior |
| Pose | RF-DETR Keypoint (preview) or MediaPipe | Apache 2.0 | 17-keypoint skeleton per person |
| Activity | Custom temporal classifier (PyTorch) over 3 s of keypoints + object-proximity features | Project code | One activity state per second with confidence |
| Cross-camera re-ID | OSNet (torchreid) appearance embeddings | MIT | Same-day only; embeddings deleted nightly |
| Pre-labeling | SAM 3, Grounding DINO | Check SAM 3 terms; Apache 2.0 | Speeds up labeling for new stores |
| Labeling tool | CVAT | MIT | Boxes, polygons, keypoints, video |
| Inference serving | NVIDIA Triton or ONNX Runtime + TensorRT | BSD-3, MIT | GPU batching across cameras |
| Floor mapping | OpenCV homography | Apache 2.0 | Image foot point → floor-plan (x, y) for heatmaps and PRD 2 |

Alternative detector: YOLO26 is faster on CPU but AGPL-3.0, so use it only with an Ultralytics commercial license.

Training data: 20–40 hours of labeled clips per store format, collected in weeks 1–4 at two pilot stores with consent signage in place. Edge sizing target: 12–16 cameras at 5 fps per GPU box, validated by a week-2 benchmark.

### Platform building blocks

| Layer | Choice | License |
| --- | --- | --- |
| Event bus | NATS JetStream | Apache 2.0 |
| Databases | PostgreSQL + PostGIS; ClickHouse for event analytics | PostgreSQL, Apache 2.0 |
| Clip storage | SeaweedFS (S3 API) | Apache 2.0 |
| Rules engine | GoRules ZEN | MIT |
| Backend / frontend | FastAPI; React | MIT |
| Auth | Keycloak | Apache 2.0 |
| MLOps | MLflow, Evidently | Apache 2.0 |
| LLM gateway | LiteLLM | MIT |

### Gemini usage

Gemini 3.8 Flash, 3.5 Flash-Lite and 2.5 Flash are free of charge on the free tier; free-tier limits are per project, shown in AI Studio, not guaranteed, and reset at midnight Pacific time (14:00–15:00 WIB).

| Use in PRD 1 | Model ID | Input |
| --- | --- | --- |
| Daily / weekly narrative summary | `gemini-3.5-flash-lite` | Aggregated metrics JSON |
| Natural-language rule creation | `gemini-3.8-flash` | User sentence + rule schema |
| "Ask the store" chat | `gemini-3.8-flash` with function calling | Metrics API results |
| Fallback on 429 | `gemini-2.5-flash` | Same |

Rules for every call: never in the real-time loop; JSON response schema validated with Pydantic; Gemini explains but never decides alerts; all calls go through LiteLLM with rate limiting, backoff and caching; features fall back to plain dashboards if quota runs out.

Privacy gate: on the free tier, submitted content is used to improve Google's products; on the paid tier it is not. PRD 1 therefore never sends frames, clips or faces to Gemini on the free tier.

### Privacy principles

- Comply with Indonesia's Personal Data Protection Law (UU PDP, Law 27/2022); run a data protection impact assessment before the pilot.
- No face recognition. People are anonymous track IDs; employees are distinguished by uniform or zone, not identity.
- Faces blurred in every stored clip.
- Default retention: raw video 14 days, event clips 90 days, structured events 13 months.
- Role-based access, audit log on every clip view, hosting in an Indonesian region.

## Delivery

### Key data entities

Store, Camera, Zone (versioned), Shift, Track, ActivitySegment (track, state, start, end, confidence), Event, Rule, Alert, MetricRollup (per minute per zone).

### Non-functional requirements

| Area | Requirement |
| --- | --- |
| Latency | Alert p95 ≤10 s; live overlay ≤2 s behind real time |
| Accuracy | Person recall ≥95% in covered zones; phone-use precision ≥85% and recall ≥75%; occupancy error ≤10% |
| Availability | 99.5% per store; 24 h local buffering when the internet is down |
| Bandwidth | Only events, metrics and blurred clips leave the store |
| Scale | Pilot 2 stores × 12 cameras; design for 500 stores |
| Privacy | Employee data reported in aggregate unless HR policy allows individual view |

### Rollout

1. Weeks 1–4: camera audit, consent signage, data collection and labeling at 2 pilot stores, detector benchmark
2. Weeks 5–10: P0 build (setup, zones, tracking, counting, phone use, outside-zone, rules, dashboard)
3. Weeks 11–14: pilot with feedback loop; tune thresholds until alert precision ≥85%
4. Weeks 15–20: P1 (full activity set, customer behavior, natural-language rules, cross-camera re-ID, multi-store view)

### Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Staff see it as surveillance; labor or legal pushback | Written monitoring policy, signage, aggregate-first reports, no face ID, employee consultation before pilot |
| Eating vs drinking vs phone confusion | Ship only robust states in P0; per-store fine-tuning; confidence thresholds; review queue |
| Poor camera angles and occlusion | Camera placement guide (≥1080p, 2.5–3.5 m height, 30–60° tilt); coverage map before install |
| Employee vs customer mislabeling | Uniform classifier + zone prior + manual correction feeding retraining |
| Gemini free-tier limits | Gemini only on aggregates; batch daily summaries; plain dashboards if quota is exhausted |

### Open questions

- [ ] Which café or retail brand and which 2 stores are the pilot?
- [ ] Does the client's HR policy allow individual-level employee reports, or aggregate only?
- [ ] What edge GPU budget per store is acceptable, and what does the camera audit show?
- [ ] Hosting: Indonesian cloud region or on-premise? The options and what each implies are in `docs/privacy-dpia.md`, section 7
