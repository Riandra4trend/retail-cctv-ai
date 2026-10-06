# ML pipeline — models for the edge box

Every model running on the edge box is open source and trained or fine-tuned here (PRD "Model stack").
Gemini is never used for perception.

```
weeks 1-4 at 2 pilot stores (consent signage in place)
  record clips ─► CVAT (boxes, tracks, keypoints, activity attributes)
        ▲             │   pre-labeling: Grounding DINO (+ SAM) ─ prelabel/
        │             ▼
  false positives   export COCO / CVAT-video
  from the web app ─► detector/       RF-DETR fine-tune ─► rfdetr-medium-store.onnx (+ classes.json)
  (dataset export)    role_classifier/ SigLIP 2 crops ─► logistic head ─► role_head.npz + siglip2-vision.onnx
                      activity/       pose + features (shared with edge) ─► temporal CNN-GRU ─► activity.onnx
                      reid/           OSNet x0.25 (torchreid) ─► osnet_x0_25.onnx
  benchmark/  week-2 edge sizing (12–16 cameras @ 5 fps per GPU box)
  monitoring/ Evidently drift reports on edge statistics; MLflow tracks every run
```

## Setup

```bash
python -m venv ml/.venv && ml/.venv/Scripts/python -m pip install -r ml/requirements.txt   # Windows
# Linux GPU box: python3 -m venv ml/.venv && ml/.venv/bin/pip install -r ml/requirements.txt
pip install -e contracts -e edge      # activity features are imported from the edge package
export MLFLOW_TRACKING_URI=http://localhost:5000   # docker compose --profile ml up -d mlflow
```

## 1. Data collection and labeling (weeks 1–4)

- Aim for 20–40 h of clips per store format, spread over opening hours, rush and quiet periods,
  day and night lighting, and every camera angle. Signage and employee consultation come first (see `docs/privacy-dpia.md`).
- Label in CVAT with these classes: `person` (attributes `role` = employee/customer and `activity` per frame),
  `phone`, `cup`, `glass`, `plate`, `food`, `tray`, `bag`, `laptop`, `packaging`, `tablet` (fixed POS/order tablets).
  Annotate tracks, not single frames, so the activity model can be trained on the same labels.
- Pre-label to save time: `python ml/prelabel/grounding_dino_prelabel.py --images <dir> --out prelabels.json`,
  then import the COCO file into CVAT and correct it.
- Split **by clip** (never by frame) to avoid leakage. Every script below does this.

## 2. Detector (RF-DETR, Apache-2.0)

```bash
python ml/detector/prepare_dataset.py --coco cvat_export/annotations/instances_default.json \
       --images cvat_export/images --out data/det --val 0.15 --test 0.1
python ml/detector/train_rfdetr.py --dataset data/det --size medium --epochs 60 --batch 8
python ml/detector/evaluate.py --dataset data/det --weights runs/rfdetr/checkpoint_best_total.pth --split test
python ml/detector/export_onnx.py --weights runs/rfdetr/checkpoint_best_total.pth --size medium --out models/
```
Acceptance criteria (PRD NFR): person recall ≥ 95 % in covered zones; phone precision ≥ 85 % and recall ≥ 75 %
at the deployed threshold. `evaluate.py` reports them and exits non-zero if they are not met (`--enforce`).

## 3. Employee vs customer (SigLIP 2 + logistic head)

```bash
python ml/role_classifier/extract_crops.py --coco <cvat coco with role attribute> --images <dir> --out data/crops
python ml/role_classifier/embed.py --crops data/crops --out data/role_embeddings.npz
python ml/role_classifier/train_head.py --embeddings data/role_embeddings.npz --out models/role_head.npz
python ml/role_classifier/export_siglip_onnx.py --out models/siglip2-vision.onnx
```
The head is trained per brand uniform. On the edge it is fused with the behind-counter zone prior,
so even a weak head still gets help from the zone prior. Manager corrections from the web app come back
through the dataset export (`/dataset/export`, source `role_correction`).

## 4. Activity (temporal classifier over 3 s of keypoints + object proximity)

```bash
python ml/activity/extract_pose.py --clips <dir> --tracks cvat_tracks.xml --out data/pose.jsonl
python ml/activity/dataset.py --pose data/pose.jsonl --labels data/activity_segments.csv --out data/activity.npz
python ml/activity/train.py --data data/activity.npz --out runs/activity
python ml/activity/export_onnx.py --checkpoint runs/activity/best.pt --out models/activity.onnx
```
Features come from `edge_agent.perception.activity_features`, the exact code the edge runs, so the
training and inference features cannot drift. Ship only robust states in P0. `train.py` reports
per-state precision and recall, and the edge uses the model only for states that pass the thresholds.

## 5. Re-ID (OSNet, MIT) — P1

```bash
python ml/reid/export_osnet.py --variant osnet_x0_25 --out models/osnet_x0_25.onnx
```
Embeddings live only in edge memory and only for the current day. They are never stored or uploaded.

## 6. Week-2 edge benchmark

```bash
python ml/benchmark/run_benchmark.py --cameras 4 8 12 16 --fps 5 --seconds 120 --out benchmark.md
```
This runs `python -m edge_agent benchmark` for each camera count with the configured detector and
writes a sizing table (achieved fps, inference p50/p95, dropped frames). Target: 12–16 cameras at 5 fps per box.

## 7. Monitoring and retraining loop

- `ml/monitoring/drift_report.py` compares a reference window with the current window of edge statistics
  (detection confidences, box sizes, people per hour, role probabilities, activity mix) using Evidently.
  It writes an HTML report and logs it to MLflow.
- `ml/monitoring/pull_feedback.py` downloads the false-positive / label-correction dataset from the API
  (`POST /api/v1/dataset/export`) so it can be re-labeled in CVAT and used in the next training round.
- Threshold tuning during the pilot (weeks 11–14) happens in the rule settings (duration, grace, cooldown)
  and in `EdgeSettings` (detection / phone confidence) until P0 alert precision is ≥ 85 %.

## Licenses

RF-DETR (Apache-2.0), SigLIP 2 (Apache-2.0), RTMPose/MMPose (Apache-2.0), OSNet/torchreid (MIT),
Grounding DINO (Apache-2.0), CVAT (MIT), MLflow and Evidently (Apache-2.0). SAM 3: check its license
terms before commercial use. YOLO26 (AGPL-3.0) is not used, since it would require an Ultralytics commercial license.
