# API changes and clarifications vs. `docs/api.md`

Every path, method, field name, error envelope and pagination format of `docs/api.md` is implemented as
written (a test cross-checks all 110 REST operations against the exported `docs/openapi.json`). The items
below are **additions** (non-breaking) or **clarifications** of behaviour the contract leaves open.

## Additions

| Where | Addition |
| --- | --- |
| `PATCH /org` | `settings.edge_settings` (object, `EdgeSettings` keys from `cctv_contracts.config`; unknown keys → 400) and `settings.feature_flags` (`outside_food`, `p1_activity_states`, `reid`, `bottleneck`, `nl_rules`, `summaries`, `chat`, `comparison`). Not echoed in `Organization.settings` (which keeps the `OrgSettings` shape). |
| `POST /stores`, `PATCH /stores/{id}` | optional `edge_settings` (store-level `EdgeSettings` overrides, merged over the org overrides). Not returned in `Store`. |
| `POST/PATCH /notification-channels` | optional write-only `secret` (webhook channels only): HMAC key for `X-CCTV-Signature`. Without it the server-wide `CCTV_WEBHOOK_SECRET` is used. |
| Webhook alerts | `POST <target>` with JSON `{type: "event.opened" \| "event.resolved", event_id, title, severity, store_name, link, event}` and headers `X-CCTV-Timestamp`, `X-CCTV-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<raw body>")>`, `X-CCTV-Event`. |
| `WS /ws` | server sends `{type: "subscribed", store_ids}` after `subscribe` (only accessible stores are kept), an immediate `dashboard` for each subscribed store, and `{type: "error", message}` for malformed client messages. Optional `?locale=id\|en` (default: the user's locale) sets the language of pushed `event` titles. |
| WebSocket close codes | `4401` unauthenticated / token expired (sockets are closed when the token expires), `4403` forbidden, `4404` camera not found. `/live` sends a `status` message with `state: "error"` before closing. |
| Error codes | `502 edge_error` (the edge box answered with an error, e.g. snapshot failed), `503 auth_unavailable` (identity provider JWKS unreachable and no cached keys), `416 range_not_satisfiable` (`/media/stream`), `400 bad_request` for an invalid pagination `cursor`. |
| `GET /readyz` | `{status, checks: {database, storage, analytics, nats}}`; 503 with the error envelope when not ready. NATS is reported but optional. Infra endpoints are also reachable under `/api/v1/*` (not in the schema). |
| `GET /analytics/dwell` | `role` also accepts `employee` and `all` (default `customer`). |
| `GET /reports/comparison` | `sort` = one of `entries` (default), `entries_change_pct`, `avg_occupancy_pct`, `median_dwell_seconds`, `avg_queue_wait_seconds`, `staff_coverage_pct`, `phone_minutes_per_shift`, `open_alerts`, `alert_precision`; rank 1 is the best value of that metric (higher is better, except queue wait, phone minutes and open alerts); prefix `-` inverts; nulls rank last. |
| OpenAPI | `x-websockets` extension documents `/ws` and `/live/{camera_id}`. |

## Clarifications

* **Status codes**: creating endpoints return `201 Created` (`POST /regions`, `/stores`, `/stores/{id}/floors`,
  `/stores/{id}/edge-devices`, `/cameras`, `/zones`, `/zone-templates`, `/shifts`, `/rules`,
  `/events/{id}/comments`, `/users`, `/notification-channels`); all other successful calls return 200 or 204
  as documented. `POST /stores/{id}/manual-counts` is an upsert and returns 200.
* **Time formats**: `LocalTime` fields in API models (`Store.opening_hours`, `day_reset_time`, shifts,
  breaks, `summary_local_time`) are `"HH:MM"`; `"HH:MM:SS"` is accepted on input. `RuleSpec` is serialized
  exactly as the contract model does, so `schedule.windows[].start/end` are `"HH:MM:SS"`.
* **Default time range** is the last 24 h everywhere (including `/events`, `/events/stats` and
  `/audit-logs`); pass `from`/`to` for older data. Spans over 400 days → 400. `bucket` defaults to `1h`.
* **`GET /events?q=`** matches zone, camera and rule names, the event type and the localized metric labels
  ("phone", "ponsel"); the title itself is generated per locale and not stored.
* **Event titles** follow `"<metric label> <value or duration> — <zone | camera | store>"`, e.g.
  `"Using phone 3 min — Bar"` / `"Menggunakan ponsel 3 mnt — Bar"`, `"Queue length 9 people — Order queue"`.
* **Media status**: `clip_status`/`snapshot_status` become `ready` only once the file is uploaded to the
  cloud (`POST /edge/events/{id}/media`); an edge-reported "ready" without the upload shows `pending`;
  an upload failure shows `failed` until a successful re-upload; media removed by retention shows `none`
  (`attributes` unchanged; `GET /events/{id}/media/{kind}` → 404).
* **Signed URLs** are relative (`/api/v1/media/stream/<token>`) unless `CCTV_PUBLIC_BASE_URL` is set;
  event media links live 15 min, floor plans 1 h. Downloads (exports) use `Content-Disposition: attachment`.
* **`Me.org`** is `null` for a user who is not a member of any organization (only possible on installs
  with several organizations); such users have no permissions.
* **Users**: `POST /users` returns 409 `duplicate` for any existing e-mail (use
  `PUT /users/{id}/assignments` for people who already logged in). Deactivating (`PATCH is_active=false`)
  or un-assigning the last active org owner returns 409 `conflict`.
* **Summaries**: `POST /reports/summaries/generate` without `date` summarises yesterday (daily) or the last
  complete Monday–Sunday week (weekly); with `date`, the day or the Monday–Sunday week containing it.
  Regenerating replaces the stored summary for (store, period, start, locale). `GET /reports/summaries`
  `limit` defaults to 30 (max 200). Scheduled summaries use the org default locale.
* **Rate limiting**: `/chat`, `/rules/from-text` and `/reports/summaries/generate` are limited per user
  (`CCTV_LLM_USER_RATE_PER_MINUTE`, default 20/min) → 429 `rate_limited` with `Retry-After`.
* **`PATCH /rules/{id}`** merges the partial body into the stored rule and re-validates the whole rule
  (422 `validation_error` with `details`); `version` increases only when something changed.
* **`GET /notification-channels?store_id=`** lists the store's channels plus the org-wide defaults.
  Org-wide channels (`store_id: null`) require `notifications.manage` at org scope.
* **Edge ingest**: `POST /edge/ingest` validates messages one by one (an invalid or foreign-store message
  is reported in `rejected` without failing the batch); > 500 messages or > 32 MB → 413. `live_state`
  and `positions` are accepted (never persisted). Media upload: clip ≤ 50 MB, snapshot ≤ 5 MB and must be
  a JPEG; the store in the token must match the event (`403 store_forbidden`).
* **`EdgeDevice.device_id`** is assigned as `edge-<token prefix>` and survives token rotation.
