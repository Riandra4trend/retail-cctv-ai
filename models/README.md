# Model files (not committed)

The edge agent loads models from this folder (mounted at `/models` in containers). They are
produced by the scripts in `ml/`. Every model is optional; without it the agent falls back
(simulator, colour-uniform classifier, heuristic activity rules, null pose).

| File | Produced by | Used for | Env var |
| --- | --- | --- | --- |
| `rfdetr-medium-store.onnx` + `rfdetr-medium-store.classes.json` | `ml/detector/train_rfdetr.py` → `export_onnx.py` | Detection (person, phone, cup, glass, plate, food, tray, bag, laptop, packaging, tablet) | `EDGE_DETECTOR=onnx`, `EDGE_DETECTOR_MODEL` |
| `rtmpose-m.onnx` | `ml/pose/export_rtmpose.md` (download + export) | 17-keypoint COCO pose (top-down, SimCC) | `EDGE_POSE=onnx`, `EDGE_POSE_MODEL` |
| `siglip2-vision.onnx` | `ml/role_classifier/export_siglip_onnx.py` | Crop embeddings for employee/customer | `EDGE_ROLE=onnx`, `EDGE_ROLE_MODEL` |
| `role_head.npz` | `ml/role_classifier/train_head.py` | Logistic head over SigLIP 2 embeddings (per brand uniform) | `EDGE_ROLE_HEAD` |
| `activity.onnx` | `ml/activity/train.py` → `export_onnx.py` | Temporal activity classifier over 3 s windows | `EDGE_ACTIVITY_MODEL` |
| `osnet_x0_25.onnx` | `ml/reid/export_osnet.py` | Same-day cross-camera re-ID (P1) | `EDGE_REID_MODEL` |
| `face_detection_yunet_2023mar.onnx` | [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) (MIT) | Extra face blur pass (privacy) | `EDGE_FACE_MODEL` |
| `packaging_catalog.npz` | `ml/role_classifier/build_packaging_catalog.py` | Outside-food detection (P2) | served via `packaging_catalog_url` |

TensorRT: ONNX Runtime builds TensorRT engines on first use and caches them next to the model
when `TensorrtExecutionProvider` is available. Warm-up can take a few minutes on the first start.
