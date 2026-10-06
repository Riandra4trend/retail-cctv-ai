# Pose model for the edge (RTMPose, Apache-2.0)

The edge's `OnnxTopDownPose` expects a **top-down RTMPose model with SimCC heads** exported to ONNX:

- input `input`: `(N, 3, 256, 192)` float32, RGB, normalized with mean `(123.675, 116.28, 103.53)`
  and std `(58.395, 57.12, 57.375)` (MMPose defaults), crop from an affine warp around the person
  box (aspect 3:4, 1.25 padding)
- outputs `simcc_x`: `(N, 17, 384)` and `simcc_y`: `(N, 17, 512)` (split ratio 2.0)
- 17 COCO keypoints in the standard order (nose, eyes, ears, shoulders, elbows, wrists, hips, knees, ankles)

## Option A: ready-made ONNX (fastest)

The RTMPose authors publish ONNX exports (e.g. `rtmpose-m_simcc-body7_pt-body7_420e-256x192`) in
the MMPose model zoo and via [`rtmlib`](https://github.com/Tau-J/rtmlib), which downloads them on first use:

```bash
pip install rtmlib
python -c "from rtmlib import RTMPose; RTMPose('https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/rtmpose-m_simcc-body7_pt-body7_420e-256x192-e48f03d0_20230504.zip', model_input_size=(192, 256))"
# copy the extracted end2end.onnx to models/rtmpose-m.onnx
```

## Option B: export with MMDeploy

```bash
pip install mmpose mmdeploy mmengine
python mmdeploy/tools/deploy.py configs/mmpose/pose-detection_simcc_onnxruntime_dynamic.py \
  rtmpose-m_8xb256-420e_body8-256x192.py rtmpose-m.pth demo.jpg --work-dir out --device cpu
cp out/end2end.onnx models/rtmpose-m.onnx
```

## Fine-tuning (optional)

CCTV angles (2.5–3.5 m high, 30–60° tilt) differ from COCO. If the keypoint quality on pilot
footage is poor, fine-tune RTMPose on 1–2k CVAT keypoint annotations from the pilot stores with
the MMPose `rtmpose-m_8xb256-420e_coco-256x192.py` recipe (lower LR, 50–100 epochs), then re-export.
The activity model (`ml/activity`) must be retrained after any pose model change, because its
features are built from these keypoints.

MediaPipe Pose (Apache-2.0) is the CPU-only alternative (`EDGE_POSE=mediapipe`); it is slower per
person and maps its 33 landmarks to the 17 COCO keypoints.
