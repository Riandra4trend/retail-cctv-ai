# Contract notes (edge)

Observations about `contracts/cctv_contracts` made while building the edge agent. Nothing in
`contracts/` was modified; the edge works around each point as described.

## Needs a change (or the same workaround in the backend seeder)

1. **Demo entrance line orientation** (`demo.py`). `DemoZone("entrance", ...)` keeps the default
   `in_side="right"`, but in `cam_entrance` the line projects from A=(0.651, 0.478) to
   B=(0.349, 0.478) and the store interior (floor point (2.0, 7.0)) is on the **left** of A→B
   (`line_side = -1`). With `"right"`, every entry would be counted as an exit.
   `edge_agent/demo_config.py` derives `in_side` from geometry (projects an interior point and
   uses `line_side`). Suggested fix: set `in_side="left"` on the demo zone, or have the backend
   seeder derive it the same way.

## Interpretations the backend / frontend should know

2. **Event message order and media status.** The edge always emits `opened` first and `closed`
   last for an event: `closed` is deferred until the media is settled (at most 120 s), and the
   outbox delivers an event's messages strictly in order (`opened < media uploads < updated <
   closed`). If a media upload fails permanently, the still-queued messages of that event are
   patched to `clip_status`/`snapshot_status = failed` with `attributes.media_error`; only when
   nothing is left to patch is a corrective `updated` sent – please apply media status fields
   from such an `updated` even after `closed`.
3. **Firing moment.** A rule fires on the first *true* reading at or after
   `started_at + duration_seconds` (never during a grace gap); `ended_at` of a closed event is
   the last time the condition was true.
4. **Track scope with both `zone_ids` and `zone_types`.** For track subjects the zone filter is the
   *union* ("inside one of them"); for zone subjects all filters must match (as documented). A
   `roles` filter on a `person` rule keeps only employees whose assigned zone has that role;
   it is ignored for `customer` rules.
5. **Counters by role.** `MetricName.ENTRIES/EXITS`, `LiveStateMessage.entries_today/exits_today`
   count non-employee crossings (customers and unknown roles); `EMPLOYEE_ENTRIES/EXITS` count
   employees. `CUSTOMERS` (zone/store) and `customers_present` are non-employees as well.
6. **Counter metric points** (`MetricPoint` for entries/exits): `sum` is the bucket total and
   `avg/min/max/last` repeat it with `samples = 1`; registered counters are sent with explicit
   zeros. Gauges carry `avg/min/max/last/sum/samples` of the 1 Hz samples.
7. **`LineCrossing.duplicate_of`** is `"<camera_id>:<track_id>"` of the crossing it duplicates.
8. **Heatmaps.** `HeatmapCell.speed_sum` is Σ speed·dt, so the average speed is
   `speed_sum / value`. For image grids `cell_size` is the cell width as a fraction of the frame
   width (64x36 cells over a 16:9 frame are square in pixels).
9. **Hybrid occupancy** is computed as `max(nonemp_balance + visible_employees, visible)` with the
   non-employee balance corrected upwards only by a sustained (20 s) visible excess; employees
   often use a staff entrance without a counting line. `line_balance` mode counts all roles.
10. **`DeviceHealth.pipeline_fps`** is analysed frames per second summed over all cameras.
11. **Packaging catalogue.** `ml/role_classifier/build_packaging_catalog.py` stores SigLIP
    embeddings (`embeddings`, `names`, `model_id`); the edge can only use it with the SigLIP
    encoder loaded (`EDGE_ROLE=onnx`). A relative `packaging_catalog_url` is resolved against
    `EDGE_BACKEND_URL` and fetched with the device token.
12. **`TableSession.max_people`** is at least 1 (a session only starts with someone seated).
