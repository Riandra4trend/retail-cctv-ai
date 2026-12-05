# Camera placement and site audit guide

Poor angles and occlusion are a top PRD risk. Use this guide for the week 1–4 camera audit and for every
new store. To connect the cameras (CCTV brands, NVR/DVR channels, phones), see
[`connecting-cameras.md`](connecting-cameras.md).

## Requirements per camera

| Item | Requirement | Why |
| --- | --- | --- |
| Resolution | ≥ 1080p main stream (the edge analyzes a 5–10 fps sample) | Phone detection needs about 12 px phones at 6 m |
| Mounting height | 2.5–3.5 m | Fewer occlusions; still enough body visible for pose |
| Tilt | 30–60° below horizontal | Stable floor homography; feet visible for zone membership |
| Lens | 2.8–4 mm (≈ 90–110° HFOV) for small cafés | Covers counter and queue with one camera |
| Lighting | ≥ 150 lux on work zones; avoid strong backlight from windows | The low-light alert fires below about 40 mean luma |
| Stream | RTSP H.264/H.265, constant bitrate, keyframe ≤ 2 s | Fast reconnects; MediaMTX recording |
| Time sync | NTP on cameras and the edge box | Event and clip timestamps |

## Coverage map (before install)

1. Draw the floor plan to scale (metres). It is uploaded later as the floor plan image.
2. Mark the work zones (bar, counter), queue, seating, entrances, staff-only areas, break room and toilets.
3. For each camera, sketch its field of view. Make sure that:
   - every **work zone** and **queue** is fully visible from at least one camera, with feet visible;
   - every **entrance** is seen from above or at a steep angle (top-down is best for line counting).
     Overlapping entrance cameras are fine, because crossings in the same counting group are de-duplicated;
   - **break rooms and toilets are not covered**, or are covered by a privacy mask;
   - POS screens or customer card terminals are covered by a privacy mask.
4. Count the cameras: the target is 12–16 cameras at 5 fps per GPU box. Validate with the week-2 benchmark (`ml/benchmark`).

## Calibration (CV-FR-04)

For each camera, click at least 4 floor points on the camera frame (5 or more recommended) and the same
points on the floor plan:
- use points **on the floor**, such as tile corners, the base of a counter, or door frame corners at floor level;
- spread them over the whole visible floor, not on a single line;
- check the result: RMSE below 0.3 m is good, while above 0.5 m triggers a warning. The projected 1 m
  grid overlay should line up with the tiles.

## Zones

- Draw zones on the **floor area** where people's feet are, not at head height.
- Entrance line: draw it across the door, slightly inside, and set the "in" side.
- Mark fixed POS/order tablets with **device** zones so they never count as phone use.
- Mark the break room (if visible) as **break room**. Phone use there is never reported.

## Health checks after install

The system raises alerts for cameras that are offline, blocked (lens covered), moved (scene drift) or in
low light (CV-FR-05). After any intentional camera adjustment, re-run calibration, check the zones, and
press **Reset reference** on the camera page.
