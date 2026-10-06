# API notes (frontend ↔ `docs/api.md`)

The web app follows `docs/api.md` exactly. This file lists the interpretations the frontend relies
on where the contract is silent, and the gaps we worked around (with how the UI degrades). Nothing
here invents endpoints.

## Interpretations / assumptions

1. **Signed media URLs** (`SignedUrl.url`, `Floor.plan_url`, `HeatmapResponse.plan_url`) may be
   absolute (`https://…`) or root-relative (`/api/v1/media/stream/<token>`). Relative URLs are resolved
   against the API origin (`resolveMediaUrl` in `src/api/client.ts`). They are used directly as
   `<img>`/`<video>` sources without an `Authorization` header (the token is the capability).
2. **Percent vs ratio**: every field named `*_pct` is treated as a percentage on a 0–100 scale
   (`occupancy.pct`, `staff_coverage_pct`, `coverage_pct`, `idle_pct`, `working_pct`,
   `entries_change_pct`, `avg_occupancy_pct`, `entry_count_error_pct`, `queue_wait_change_pct`,
   `ManualCount.error_pct`, `TablesResponse.occupancy_pct`). `precision`, `precision_30d`,
   `alert_precision` and `confidence` are ratios 0–1 (as the PRD goal "≥ 0.85" implies).
3. **Time of day**: `LocalTime` is `"HH:MM"`, but `RuleSpec.schedule.windows[].start/end` come from a
   Pydantic `time` and may serialize as `"HH:MM:SS"`. The UI accepts both and always sends `"HH:MM"`.
4. **WebSocket close codes** are not specified. `/ws`: close codes `4401`, `4403` and `1008` mean
   "token rejected" — the client renews the access token (OIDC silent renew) before reconnecting.
   `/live/{camera_id}`: `4401`/`1008` renew the token and reconnect (the tile gives up after 3
   consecutive auth failures), `4403` shows "no permission" and `4404` "camera not found" without
   retrying. Any other close reconnects with exponential backoff (1 s → 30 s, jitter). The realtime
   socket sends `ping` every 25 s and reconnects when nothing was received for 70 s; a live tile shows
   "stalled" when no frame arrived for 5 s.
5. **Realtime `event` messages** do not say whether an event was created or updated. The events list
   merges known ids in place and prepends unknown ids that match the active filters.
6. **`false_positive_reason`** is free text in the contract. The UI offers a fixed list of reasons and
   sends stable codes (`wrong_role`, `wrong_activity`, `not_a_person`, `occlusion`, `duplicate`,
   `other`) so the dataset can be grouped; any additional comment goes to `comment`.
7. **Live view `settings`**: the client sends `{ type: "settings", fps, width }` after connecting and
   on layout changes (1 tile ≈ 1280 px / 10 fps, 2×2 ≈ 960 px / 5 fps, 3×3 ≈ 640 px / 3 fps). Sockets
   are closed while the browser tab is hidden (the server stops `live_start` renewals on disconnect).
8. **Dev login** `expires_in` is used to expire the dev session client-side; an expired or rejected
   token returns the user to the dev login page with a "session expired" notice.
9. **OIDC `audience`** from `GET /auth/config` is not sent to Keycloak (Keycloak sets `aud` through
   client scopes/mappers); the backend validates it. Silent renew uses the refresh token, with
   `/auth/silent-callback` as the iframe fallback page.
10. **Staff roles**: `StoreSummary` (from `/me`) has no `staff_roles`, so role pickers load
    `GET /stores/{id}` and fall back to `Organization.settings.staff_roles` when the store list is empty.
11. **Language**: the UI language is sent as `Accept-Language` on every request; changing it refetches
    all queries so server-generated text (event titles, rule descriptions, summaries) is re-localized.
    `PATCH /me { locale }` (profile language) is only changed from the profile dialog.
12. **Liveness**: `GET /healthz` lives at the backend root (not under `/api/v1`) and is never called by
    the SPA; the web container's nginx answers its own `/healthz` locally. The System health page uses
    `GET /health/overview` and `GET /health/cameras`.
13. **Edge device tokens** from `POST /stores/{id}/edge-devices` and the rotate call are shown exactly
    once in a modal and never stored by the client (rotate: `POST /edge-devices/{id}/rotate-token`).
14. **Zone versions** (`GET /zones/{id}/versions`) are preview-only: an older version is drawn as a
    dashed outline; there is no restore call, so restoring means redrawing and saving (which creates a
    new version).

## Gaps and how the UI degrades

1. **No single-floor endpoint** (`GET /floors/{id}` does not exist): floors are always loaded with
   `GET /stores/{id}/floors` and looked up client-side.
2. **Audit actions are not enumerable**: the audit-log filter offers the known actions from the
   contract (`clip.view`, `clip.export`, `snapshot.view`, `snapshot.live`, `live.view`, `rule.*`,
   `dataset.export`, …) plus a free-text action.
3. **Image-space heatmap background**: `/analytics/heatmap?camera_id=` returns no background image and
   `GET /cameras/{id}/snapshot` needs `live.view`, which analysts (`reports.customer`) do not have. The
   heatmap then renders on a neutral background with an explanatory note. Suggestion: include a
   (masked) background URL in the heatmap response or allow the snapshot for `reports.customer`.
4. **Dataset export takes explicit ids only**: `POST /dataset/export` accepts `item_ids` (≤ 5000), not
   filters. "Export filtered items" pages through `GET /dataset/items` with the active filters
   (200 per page) and sends at most the first 5000 ids, with a warning when the list was cut.
   Suggestion: accept the list filters in the export request.
