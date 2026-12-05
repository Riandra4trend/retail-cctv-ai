# Edge agent

The edge agent runs on one box per store (PRD 1, `docs/architecture.md` §3). It reads the store's
cameras, applies privacy masks, detects / tracks / classifies people, computes zone, queue,
occupancy, activity and phone-use analytics, evaluates the rules at 1 Hz, cuts blurred clips for
events and forwards everything through a durable SQLite outbox to the cloud (NATS JetStream or
HTTPS). Raw video never leaves the box.

```
camera → privacy mask → detector (batched) → ByteTrack → pose → role (uniform + zone prior)
       → phone / objects → activity (3 s smoothing) → zones / lines → ring buffer
store  → visible de-dup on the floor → occupancy, queues, density, coverage, heatmaps, tables
1 Hz   → assignment, segments, rollups, RULES ENGINE → events (+ snapshot, 20 s clip)
       → outbox (SQLite, 24 h) → NATS JetStream / HTTPS          live view → core NATS / LAN MJPEG
```

## Quick start (development, Windows / Linux / macOS)

```bash
python -m venv edge/.venv
edge/.venv/Scripts/python -m pip install -e ./contracts -e "./edge[test]"   # Linux/macOS: edge/.venv/bin/python
cd edge
.venv/Scripts/python -m pytest                       # unit + end-to-end tests (slow accuracy test excluded)
.venv/Scripts/python -m pytest -m slow               # 65-minute accuracy run on the simulator (~4 min)
.venv/Scripts/python -m edge_agent simulate --minutes 30 --force-anomalies --out sim.jsonl
```

Python 3.12+ (the Docker images use 3.12; 3.14 works locally). Heavy ML packages (torch, rfdetr,
transformers, mediapipe, onnxruntime-gpu, onnx) are optional: every backend falls back gracefully
and the tests never need them.

## Commands

| Command | What it does |
| --- | --- |
| `python -m edge_agent run` | Production agent: config sync, pipeline, outbox forwarder, NATS commands, local HTTP. |
| `python -m edge_agent simulate --minutes 30 --speed 60 --store kemang --out sim.jsonl [--force-anomalies]` | Full pipeline on the simulated demo café with a simulated clock. Every outgoing message is written as one JSON line; a summary (messages per kind, events per type, crossings, ground truth) is printed. `--speed 0` (default) runs as fast as possible; `--speed 60` paces at 60x real time. Options: `--start HH:MM` (store-local, default 08:00 today), `--fps`, `--width` (render width, default 640), `--seed`, `--traffic`, `--anomaly-rate`, `--p1`, `--reid`, `--bottleneck`, `--data-dir`. |
| `python -m edge_agent probe <url> [--snapshot out.jpg]` | Open a stream (`rtsp://`, `rtsps://`, `http(s)://`, `file://`, `sim://cam_bar`) and report resolution, fps, codec. |
| `python -m edge_agent discover [--timeout 4] [--username u --password p]` | ONVIF WS-Discovery on the LAN; stream URLs from the media service when the `onvif` package and credentials are available, otherwise common RTSP paths for the vendor. |
| `python -m edge_agent benchmark --cameras 16 --fps 5 --seconds 60 [--json] [--source URL]` | Week-2 sizing benchmark with the configured detector (simulated cameras unless `--source`). `--json` prints one JSON object on the last stdout line with `achieved_fps_per_camera`, `inference_ms_p50`, `inference_ms_p95`, `dropped_frames`, `gpu_util_pct`, `cameras`, `fps`, `seconds`, `detector` (parsed by `ml/benchmark/run_benchmark.py`). |

## Configuration

Everything store-specific (cameras, zones, shifts, rules, thresholds in `EdgeSettings`) comes from
the cloud document `GET /api/v1/edge/config` (`cctv_contracts.config.EdgeConfig`), cached at
`$EDGE_DATA_DIR/config_cache.json` so the box keeps working offline. The environment only
describes the box:

| Variable | Default | Meaning |
| --- | --- | --- |
| `EDGE_DEVICE_ID` | `edge-dev` | Device id put on every message. |
| `EDGE_TOKEN` | - | Edge device token (Bearer) for `/api/v1/edge/*`. Without it the agent uses `EDGE_CONFIG_FILE` / `EDGE_DEMO_STORE`. |
| `EDGE_BACKEND_URL` | `http://localhost:8000` | Backend base URL (config, HTTP ingest, media uploads). |
| `EDGE_NATS_URL` | - | e.g. `nats://nats:4222`: JetStream ingest, commands (`cctv.cmd.<store>`), live frames, live state. |
| `EDGE_NATS_USER` / `EDGE_NATS_PASSWORD` / `EDGE_NATS_TOKEN` / `EDGE_NATS_CREDS` | - | NATS authentication (user+password, token or a `.creds` file). |
| `EDGE_TRANSPORT` | `nats` | `nats` (JetStream, media over HTTPS) or `http` (`POST /api/v1/edge/ingest`). Falls back to `http` when no NATS URL is set. |
| `EDGE_DATA_DIR` | `data` | Outbox DB, config cache, media, camera references, packaging catalogue. |
| `EDGE_MODELS_DIR` | `models` | Model folder (`/models` in containers). |
| `EDGE_CONFIG_FILE` | - | Local `EdgeConfig` JSON used when there is no backend token. |
| `EDGE_DEMO_STORE` | - | `kemang` / `senopati`: build the demo store config locally (no backend). |
| `EDGE_DETECTOR` | `sim` | `sim` (simulator ground truth), `onnx` (RF-DETR ONNX export), `rfdetr` (PyTorch package; falls back to `onnx`). |
| `EDGE_DETECTOR_MODEL` | `models/rfdetr-medium-store.onnx` | Detector model; class names from `<model>.classes.json`. |
| `EDGE_DETECTOR_SIZE` | `560` | Input resolution when the ONNX input shape is dynamic. |
| `EDGE_POSE` | `sim` | `sim`, `onnx` (RTMPose SimCC), `mediapipe`, `none`. |
| `EDGE_POSE_MODEL` | `models/rtmpose-m.onnx` | RTMPose model (256x192). |
| `EDGE_ROLE` | `color` | Employee/customer evidence: `onnx` (SigLIP 2 ONNX + head), `siglip` (transformers), `color` (uniform colour), `none`. |
| `EDGE_ROLE_MODEL` | `models/siglip2-vision.onnx` | SigLIP vision encoder (`onnx`), or a Hugging Face id for `siglip` (default `google/siglip2-base-patch16-224`). |
| `EDGE_ROLE_HEAD` | `models/role_head.npz` | Logistic head over the embeddings. |
| `EDGE_UNIFORM_COLORS` | dark green | JSON list of HSV ranges, e.g. `[{"name":"green","lower":[62,90,35],"upper":[90,255,170]}]` (H 0-179; `lower.h > upper.h` wraps for red). |
| `EDGE_ACTIVITY_MODEL` | `models/activity.onnx` | Temporal activity classifier (+ `activity.json` sidecar); heuristics without it. |
| `EDGE_REID_MODEL` | `models/osnet_x0_25.onnx` | OSNet re-ID (P1, `reid_enabled`); colour histograms without it. |
| `EDGE_FACE_MODEL` | `models/face_detection_yunet_2023mar.onnx` | Optional YuNet face detector for an extra blur pass. |
| `EDGE_RULE_EVALUATOR` | `native` | `native` (`cctv_contracts.rules.compare`) or `zen` (GoRules ZEN expressions, `zen-engine`). |
| `EDGE_HTTP_PORT` | `8090` | Local HTTP (`/healthz`, `/metrics`, `/status`, `/live/<camera_id>`); `0` disables it. |
| `EDGE_LOCAL_TOKEN` | - | Token for the LAN MJPEG view `/live/<camera_id>?token=…` (disabled when unset). |
| `EDGE_LOG_LEVEL` (or `LOG_LEVEL`) | `info` in production, `debug` elsewhere | `run` writes JSON lines to stdout (`ts`, `level`, `service`, `version`, `env`, `logger`, `msg` plus fields); the other commands log readable text to stderr. Credentials in URLs, tokens and passwords are always masked; repeating pipeline errors are logged at most once a minute per source with a `suppressed` count. |
| `EDGE_ENV` | `development` | `production` in the images; picks the default log level. |
| `APP_VERSION` | `dev` | Agent version in heartbeats and log lines when no root `package.json` is present (pass `--build-arg APP_VERSION=...` to `docker build`). |
| `EDGE_CONFIG_POLL_SECONDS` | `30` | Config poll interval (`If-None-Match`; a `config_changed` command refreshes at once). |
| `EDGE_PIPELINE_MAX_FPS` | - | Cap on the pipeline tick rate. |
| `EDGE_LIVE_MAX_CAMERAS` | `8` | Concurrent live-view cameras. |
| `EDGE_SIM_SPEED` | `1.0` | `run` with `sim://` cameras: values other than 1 run the whole agent on an accelerated clock (timestamps are simulated). |
| `EDGE_SIM_SEED` / `EDGE_SIM_TRAFFIC` / `EDGE_SIM_ANOMALY_RATE` | `42` / `1.0` / `1.0` | Simulator seed, customer traffic factor and anomaly rate. |
| `EDGE_SIM_RENDER_WIDTH` | `1280` | Render width of `sim://` cameras. |

An `.env` file in the working directory is read as well.

## Models (`models/`, `/models` in containers)

File names follow the repository's `models/README.md` (produced by `ml/`). All optional.

| File | Used for | Format expected by the edge |
| --- | --- | --- |
| `rfdetr-medium-store.onnx` + `rfdetr-medium-store.classes.json` | Detection | Input `B x 3 x H x W` (RGB, ImageNet mean/std, square resize); outputs boxes `(B, Q, 4)` normalized `cx, cy, w, h` and logits `(B, Q, C)` (sigmoid, top-300, threshold). `classes.json` is a list of names (canonical names or COCO names; COCO-91 assumed without it). Fixed batch 1 exports are run in a loop. |
| `rtmpose-m.onnx` | Pose | RTMPose SimCC, input `1 x 3 x 256 x 192`, outputs `simcc_x (N,17,384)`, `simcc_y (N,17,512)`. |
| `siglip2-vision.onnx` (+ `.json`) | Role embeddings | Input `pixel_values (B,3,S,S)`, output `embeddings` (L2-normalized); sidecar `input_size`, `mean`, `std`, `color`. |
| `role_head.npz` | Role head | `W (D,)`, `b`, `embedding_dim`, `model_id`, `metrics`. |
| `activity.onnx` (+ `activity.json`) | Activity | Input `features (B, T, F)`, output `logits (B, num_states)`; sidecar `states`, `feature_names` (must equal `FEATURE_NAMES` of this build, otherwise the model is refused), `window` (= `T`), `deployable_states` (the model only decides these; heuristics keep the rest). |
| `osnet_x0_25.onnx` | Re-ID (P1) | Input `images (B,3,256,128)` ImageNet mean/std, output `features`. |
| `face_detection_yunet_2023mar.onnx` | Extra face blur | OpenCV Zoo YuNet. |
| `packaging_catalog.npz` | Outside food (P2) | Downloaded from `packaging_catalog_url`: `embeddings (N, D)`, `names`, `model_id` (SigLIP, needs `EDGE_ROLE=onnx`), or a colour-histogram catalogue with `embedder="color_hist"`. |

### GPU and TensorRT

`edge/Dockerfile.gpu` installs `onnxruntime-gpu` (CUDA 12, cuDNN 9). Execution providers are
chosen in the order TensorRT → CUDA → CPU among those the runtime offers. With
`--build-arg WITH_TENSORRT=1` the TensorRT runtime is installed and ONNX Runtime builds FP16 engines
on first use, cached in `$EDGE_MODELS_DIR/trt_cache` (first start can take minutes; keep the
models folder writable). Check the providers in the startup log (`ONNX detector loaded`). Size the
box with `benchmark` (target: 12–16 cameras at 5 fps).

## Data flow and guarantees

* **Privacy**: masks are filled before detection, health checks, the ring buffer, snapshots and
  live frames; detections inside masks are dropped. Heads are blurred (keypoint head box, else the
  top of the person box, plus YuNet faces when configured) in every snapshot and clip before
  anything is written; the ring buffer is in memory only. Re-ID embeddings live in memory for the
  current day only. Camera reference frames on disk have every person blurred.
* **Outbox** (`$EDGE_DATA_DIR/outbox.db`): every durable message is written first, delivered
  in `(priority, id)` order with per-event ordering (`opened < media < updated < closed`),
  exponential backoff with jitter (cap 300 s), poison messages dropped, 401/403 pause delivery.
  Retention: `buffer_max_hours` / `buffer_max_mb`, dropping heatmaps → metrics/visits/... → health
  before events. Live state and positions are ephemeral (never buffered).
* **Events**: `opened` immediately on firing, blurred snapshot + 20 s clip (10 s pre / 10 s post,
  constant fps) uploaded to `/api/v1/edge/events/{id}/media`, then `updated` with media status,
  `closed` last. Clips are H.264 MP4 via ffmpeg (system binary, else the static build bundled with
  `imageio-ffmpeg`), falling back to OpenCV encoders.
* **Hot reload**: unchanged cameras keep their tracks, unchanged zones keep membership state,
  unchanged rules keep their episodes; changed/deleted/disabled rules close open events with
  `attributes.closed_reason`.

## Accuracy notes (simulator)

* Entrance counting: per-track side change confirmed by 2 observations (or the track ending on the
  new side), the tracker's first tentative detection as the starting side, a 1.5 s re-cross guard
  and role deferral (≤10 s); a track that breaks up at the line is stitched to its successor
  (≤2.5 s, close by, moving the same way). The 65-minute accuracy test (5 fps, 06:55–08:00 incl. a
  crowd burst) counts 63 of 64 entries and 48 of 48 exits; mean absolute occupancy error is 6 % of
  the true occupancy (13 % for a visible-people count alone).
* Occupancy (`hybrid`): non-employee line balance + visible employees, corrected upwards only by a
  sustained (20 s) visible excess, so short cross-camera double counts cannot inflate it.
* Tracking: ByteTrack with time-based Kalman filtering, a low-fps distance stage and an appearance
  gate (clothing colour) that stops an occluded person's id from jumping to someone in front.
* Employee assignment survives track fragmentation and ID swaps: a new employee track near where
  an assigned one ended inherits it, including a replacement born during the lost-track overlap
  or one that only became "employee" after a swap (window measured from when it was first
  labelled an employee). Each assignment carries an anonymous identity (`emp-<n>`) that is used as
  the rule subject key, so outside-zone and phone-use timers keep running across fragments
  instead of restarting; one subject per identity per tick (the camera that sees the assigned
  zone decides inside/outside). A work zone hidden behind people keeps its last staff count for
  3 minutes (no false "unstaffed" alerts from a queue blocking the camera).

## Activity features (stable API shared with `ml/`)

`edge_agent/perception/activity_features.py` is the single source of truth for the temporal
classifier's input; `ml/activity` trains on it. Do not change it without retraining:

| Name | Meaning |
| --- | --- |
| `WINDOW_SECONDS = 3.0`, `FEATURE_FPS = 5`, `T = 15` | One window = 3 s resampled to 5 fps. |
| `STATES` | Ordered model output classes (`standing, walking, sitting, idle, working, eating, drinking, using_phone, queueing, carrying_food, carrying_drink`); `outside_zone` and `unknown` are not model outputs. |
| `FEATURE_NAMES`, `F` | Feature order: 17 keypoint x, 17 y, 17 confidences (relative to the box centre, in box heights, x aspect-corrected), box aspect/height, floor speed (m/s), image speed (heights/s), calibrated flag, phone/drink/food distances, wrist–nose distances, knee angles, torso tilt, zone flags (work, counter, queue, seating, staff_only, break_room), phone score. |
| `FrameObservation` | Per-frame input record (`t, box, keypoints (17,3), speed_mps, speed_hps, object_dist, zone_types, phone_score, frame_aspect`). |
| `build_frame_features(obs) -> (F,)` | One observation to a float32 vector. |
| `build_window(history, t_end=None) -> (T, F)` | Latest observation at or before each step; edge padding before the track started. |
| `FEATURE_VERSION` | Bumped on any layout change. |

## Health and observability

* `GET /healthz`: 200 while the pipeline ticks, 503 when stalled for 30 s.
* `GET /metrics`: Prometheus (`edge_pipeline_fps`, `edge_inference_ms_p50/p95`,
  `edge_outbox_depth`, `edge_outbox_oldest_age_seconds`, `edge_outbox_dropped`, `edge_uplink_online`,
  `edge_camera_status{camera_id}`, `edge_camera_analysis_fps{camera_id}`, `edge_camera_tracks{camera_id}`, events).
* `GET /status`: JSON snapshot of the pipeline, cameras, uplink and config sync.
* Health messages every 30 s and on every camera status change: camera status, fps, resolution,
  codec, brightness, sharpness, drift score and flags (offline, blocked, low light, moved, low fps);
  device CPU/memory/disk/GPU, inference latency, outbox depth/age/drops, `config_error`.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| `no configuration` at start | Set `EDGE_TOKEN` (+ `EDGE_BACKEND_URL`), or `EDGE_CONFIG_FILE`, or `EDGE_DEMO_STORE=kemang`. |
| `backend rejected the edge device token` | Token rotated/revoked: update `EDGE_TOKEN`. The agent keeps running on the cached config and buffers messages. |
| Camera `offline` with `cannot open stream` | `python -m edge_agent probe <url>`; check credentials, RTSP port 554 and that the stream is H.264/H.265. RTSP uses TCP. |
| Clips are `video/mp4` with codec `mpeg4` or `.webm` | No ffmpeg found: install `imageio-ffmpeg` (dependency) or a system ffmpeg with libx264. |
| `JetStream stream ... not available yet` | The backend creates the `CCTV_INGEST` stream; messages stay in the outbox meanwhile. |
| Outbox growing | `GET /status` → `uplink`; `outbox_oldest_age_seconds` in health. Retention drops low-priority data first. |
| Pipeline overloaded warning | Analysis fps is lowered automatically (never below 2 fps); run `benchmark`, reduce cameras or use the GPU image. |
| Slow first start on GPU | TensorRT engine build; it is cached in `models/trt_cache`. |
| Activity model refused | Its sidecar `feature_names`/`window` do not match this build: retrain with the current `activity_features.py`. |
