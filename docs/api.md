# REST & WebSocket API (v1)

This is the binding contract between `backend/` and `frontend/`. Shapes are written in TypeScript
notation. `UUID` and `ISODate` are strings. `ISODate` is ISO-8601 UTC with `Z`, `LocalTime` is `"HH:MM"`,
and `LocalDate` is `"YYYY-MM-DD"`. Optional fields (`?`) may be omitted in requests. In responses they are
always present, set to `null` when unknown. Types imported from `contracts/` (RuleSpec, metric catalog
entries, ProbeResult, DiscoveredCamera, DeviceHealth, LiveFrameMeta) keep exactly the field names
defined there.

## 0. Conventions

- Base path `/api/v1`. JSON bodies use UTF-8.
- **Auth**: `Authorization: Bearer <access token>`. Browsers' WebSockets pass `?token=<access token>`; the API,
  nginx and the Cloudflare Worker log paths without their query string, so that token is not written to their logs.
  Edge devices use `Authorization: Bearer <edge device token>` on `/edge/*` only.
- **Locale**: `Accept-Language: id` or `en` (default `id`). It sets the language of server-generated
  text: titles, rule descriptions, notifications, summaries, chat.
- **Errors**: every non-2xx response has the body
  `{ "error": { "code": string, "message": string, "details": any | null, "request_id": string | null } }`,
  and the `X-Request-ID` response header carries the same id. Clients branch on and localize `code`, which is
  stable; `message` is a short English sentence for a client that does not know the code. Neither contains
  exception text, provider responses, SQL, stack traces, environment variable names or internal URLs. A request
  may send its own `X-Request-ID` (1 to 128 characters from `A-Z a-z 0-9 . _ : -`), which the API keeps;
  otherwise it uses Cloudflare's `cf-ray` or a new id. The id is on every server log line of that request.
  | Status | code |
  | --- | --- |
  | 400 | `bad_request`, `invalid_geometry`, `invalid_calibration` |
  | 401 | `unauthenticated`, `token_expired` |
  | 403 | `forbidden`, `individual_reports_disabled`, `store_forbidden` |
  | 404 | `not_found` |
  | 405 | `method_not_allowed` |
  | 406 | `not_acceptable` |
  | 409 | `invalid_transition`, `conflict`, `duplicate` |
  | 413 | `payload_too_large` |
  | 415 | `unsupported_media_type` |
  | 416 | `range_not_satisfiable` (a media `Range` outside the file) |
  | 422 | `validation_error` (`details`: `[{ loc: (string|number)[], msg: string }]`) |
  | 429 | `rate_limited` |
  | 500 | `internal_error` (the cause is logged under the request id and never returned) |
  | 502 | `edge_error` (the store's edge box answered with an error; `message` says what to do) |
  | 503 | `edge_unavailable` (store's edge box is offline), `llm_unavailable`, `auth_unavailable` (the identity provider cannot be reached), `service_unavailable` (`/readyz` with the failed checks in `details`) |
  | 504 | `edge_timeout` |

  Any other status uses the code `error`. When no envelope arrives, the web app assigns one of three codes itself:
  `network_error` (no response: offline, or the server cannot be reached), `service_unavailable` for a proxy or
  Cloudflare error page (5xx or 52x without the envelope), and `invalid_response` for a body that is not the
  expected JSON (for example an HTML page with status 200)
- **Pagination** (events, audit logs, notifications, dataset): `?limit=<1..200, default 50>&cursor=<opaque>`.
  Responses are `Page<T> = { items: T[]; next_cursor: string | null }`. Other lists return plain arrays.
- **Time ranges**: `from`, `to` (ISODate). The default is the last 24 h and the maximum span is 400 days.
  `bucket` is `15m | 1h | 1d`. Hour and day buckets align to the store's local timezone, and returned
  `ts` values are bucket starts in UTC.
- **Multi-value query params** are comma separated: `store_ids=a,b`.
- Every store-scoped endpoint checks the caller's permission for that store, so a user without access
  gets `403 store_forbidden`. List endpoints silently filter to accessible stores.

## 1. Roles and permissions (CV-FR-100)

`Role = "owner" | "area_manager" | "store_manager" | "hr_viewer" | "analyst" | "admin"`

A role is assigned with a scope: `scope_type: "org" | "region" | "store"`, `scope_id: UUID`. A region
scope covers all stores in the region.

| Permission | owner | area_manager | store_manager | hr_viewer | analyst | admin |
| --- | :-: | :-: | :-: | :-: | :-: | :-: |
| `org.manage` (org settings, HR policy) | ✓ | | | | | |
| `users.manage` | ✓ | | | | | ✓ |
| `stores.manage` (stores, floors, edge devices) | ✓ | | | | | ✓ |
| `cameras.manage` (cameras, masks, calibration) | ✓ | | | | | ✓ |
| `zones.manage` (zones, templates) | ✓ | | ✓ | | | ✓ |
| `shifts.manage` | ✓ | ✓ | ✓ | | | |
| `rules.manage` | ✓ | ✓ | ✓ | | | ✓ |
| `notifications.manage` (channels/recipients) | ✓ | ✓ | ✓ | | | ✓ |
| `live.view` | ✓ | ✓ | ✓ | | | ✓ |
| `events.view` | ✓ | ✓ | ✓ | | ✓ | ✓ |
| `events.manage` (workflow, comments, label correction) | ✓ | ✓ | ✓ | | | |
| `clips.view` | ✓ | ✓ | ✓ | | | |
| `clips.export` | ✓ | ✓ | ✓ | | | |
| `reports.workforce` (aggregate) | ✓ | ✓ | ✓ | ✓ | | |
| `reports.workforce_individual` (also needs org setting) | ✓ | | | ✓ | | |
| `reports.customer` | ✓ | ✓ | ✓ | | ✓ | |
| `reports.comparison` | ✓ | ✓ | | | ✓ | |
| `ai.chat` | ✓ | ✓ | ✓ | | ✓ | |
| `audit.view` | ✓ | | | | | ✓ |
| `retention.manage` | ✓ | | | | | |
| `health.view` | ✓ | ✓ | ✓ | | | ✓ |
| `dataset.manage` | ✓ | | | | ✓ | ✓ |

## 2. Auth & identity

| Method | Path | Body / Query | Response |
| --- | --- | --- | --- |
| GET | `/auth/config` (public) | | `{ mode: "oidc" \| "dev"; issuer: string \| null; client_id: string \| null; audience: string \| null }` |
| POST | `/auth/dev-login` (dev mode only, else 404) | `{ email: string }` | `{ access_token: string; token_type: "bearer"; expires_in: number }` |
| GET | `/me` | | `Me` |
| PATCH | `/me` | `{ name?: string; locale?: "id" \| "en" }` | `Me` |

```ts
interface Me {
  user: User;
  org: Organization;
  assignments: RoleAssignment[];
  org_permissions: Permission[];                 // permissions granted at org scope
  store_permissions: Record<UUID, Permission[]>; // effective permissions per accessible store
  stores: StoreSummary[];                        // accessible stores, sorted by name
}
interface User { id: UUID; email: string; name: string; locale: "id" | "en"; is_active: boolean; created_at: ISODate; last_login_at: ISODate | null }
interface RoleAssignment { id: UUID; role: Role; scope_type: "org" | "region" | "store"; scope_id: UUID; scope_name: string }
interface StoreSummary { id: UUID; name: string; code: string; region_id: UUID | null; timezone: string }
```

## 3. Organization, regions, stores, floors, edge devices

```ts
interface Organization { id: UUID; name: string; default_locale: "id" | "en"; settings: OrgSettings }
interface OrgSettings {
  hr_individual_reports: boolean;   // HR policy allows individual-level employee reports
  default_timezone: string;         // "Asia/Jakarta"
  staff_roles: string[];            // ["barista", "cashier"]
  gemini_enabled: boolean;
  gemini_paid_tier: boolean;        // informational; frames are never sent on any tier
  summary_local_time: LocalTime;    // when daily summaries are generated, store-local
  weekly_summary_day: number;       // 0=Mon..6=Sun
}
interface Region { id: UUID; name: string; store_count: number }
interface Store {
  id: UUID; org_id: UUID; region_id: UUID | null; name: string; code: string; address: string | null;
  timezone: string; opening_hours: TimeWindow[]; capacity: number | null;
  occupancy_mode: "line_balance" | "visible" | "hybrid"; day_reset_time: LocalTime;
  staff_roles: string[];            // empty = inherit org staff_roles
  edge_status: "online" | "offline" | "never"; camera_count: number; created_at: ISODate;
}
interface TimeWindow { days: number[]; start: LocalTime; end: LocalTime }   // 0=Mon..6=Sun; end<=start crosses midnight
interface Floor {
  id: UUID; store_id: UUID; name: string; level: number; width_m: number; height_m: number;
  plan_url: string | null;          // signed media URL (valid 1 h) or null if no plan uploaded
  plan_width_px: number | null; plan_height_px: number | null;
}
interface EdgeDevice {
  id: UUID; store_id: UUID; name: string; device_id: string; status: "online" | "offline" | "never";
  last_seen_at: ISODate | null; version: string | null; config_version: string | null;
  health: DeviceHealth | null; created_at: ISODate;
}
```

| Method | Path | Permission | Body / Query | Response |
| --- | --- | --- | --- | --- |
| GET | `/org` | any | | `Organization` |
| PATCH | `/org` | org.manage | `{ name?; default_locale?; settings?: Partial<OrgSettings> }` | `Organization` |
| GET | `/regions` | any | | `Region[]` |
| POST | `/regions` | stores.manage (org) | `{ name }` | `Region` |
| PATCH / DELETE | `/regions/{id}` | stores.manage (org) | `{ name }` | `Region` / 204 (409 if stores attached) |
| GET | `/stores` | any | | `Store[]` (accessible) |
| POST | `/stores` | stores.manage (org/region) | `StoreCreate = { name; code; region_id?; address?; timezone?; opening_hours?; capacity?; occupancy_mode?; day_reset_time?; staff_roles? }` | `Store` (also auto-creates the `auto_create` rule templates for the store) |
| GET / PATCH / DELETE | `/stores/{id}` | read: any / write: stores.manage | `Partial<StoreCreate>` | `Store` / 204 |
| GET | `/stores/{id}/floors` | any | | `Floor[]` |
| POST | `/stores/{id}/floors` | stores.manage | `{ name; level?; width_m; height_m }` | `Floor` |
| PATCH / DELETE | `/floors/{id}` | stores.manage | partial | `Floor` / 204 |
| PUT | `/floors/{id}/plan` | stores.manage | multipart `file` (png/jpeg/webp ≤ 10 MB) | `Floor` |
| GET | `/stores/{id}/edge-devices` | stores.manage or health.view | | `EdgeDevice[]` |
| POST | `/stores/{id}/edge-devices` | stores.manage | `{ name }` | `EdgeDevice & { token: string }` (token shown once) |
| POST | `/edge-devices/{id}/rotate-token` | stores.manage | | `EdgeDevice & { token: string }` |
| DELETE | `/edge-devices/{id}` | stores.manage | | 204 |

## 4. Cameras (CV-FR-01..05)

```ts
interface Camera {
  id: UUID; store_id: UUID; floor_id: UUID | null; name: string;
  stream_url_masked: string;        // credentials replaced by "***"
  enabled: boolean; analysis_fps: number; ptz: boolean; onvif_xaddr: string | null;
  status: "online" | "degraded" | "offline" | "disabled" | "unknown";
  input_fps: number | null; analysis_fps_actual: number | null; width: number | null; height: number | null;
  codec: string | null; last_frame_at: ISODate | null; health_flags: ("blocked" | "moved" | "low_light" | "low_fps")[];
  privacy_masks: [number, number][][];   // normalized polygons
  calibration: Calibration | null; overlaps_with: UUID[]; created_at: ISODate; updated_at: ISODate;
}
interface CameraCreate { store_id: UUID; name: string; stream_url: string; floor_id?: UUID | null; enabled?: boolean; analysis_fps?: number; ptz?: boolean; onvif_xaddr?: string | null }
type CameraUpdate = Partial<Omit<CameraCreate, "store_id">> & { overlaps_with?: UUID[] };
interface Calibration {
  floor_id: UUID; image_points: [number, number][]; floor_points: [number, number][];  // floor points in metres
  homography: number[][];   // 3x3 normalized image -> floor metres
  rmse_m: number; point_errors_m: number[]; warnings: string[];
  calibrated_at: ISODate | null; calibrated_by: string | null;   // null for previews
}
```

| Method | Path | Permission | Body / Query | Response |
| --- | --- | --- | --- | --- |
| GET | `/cameras?store_id=` | any (store) | | `Camera[]` |
| POST | `/cameras` | cameras.manage | `CameraCreate` | `Camera` |
| GET / PATCH / DELETE | `/cameras/{id}` | read any / write cameras.manage | `CameraUpdate` | `Camera` / 204 (soft delete; zones deactivated) |
| POST | `/stores/{id}/cameras/discover` | cameras.manage | `{ timeout_seconds?; username?; password? }` | `DiscoveredCamera[]` (via edge; 503/504 if edge offline) |
| POST | `/stores/{id}/cameras/probe` | cameras.manage | `{ url: string }` | `ProbeResult` (via edge) |
| GET | `/cameras/{id}/snapshot?masked=true&width=1280` | live.view, or cameras.manage for `masked=false` | | `image/jpeg` (via edge; audited `snapshot.live`) |
| PUT | `/cameras/{id}/privacy-masks` | cameras.manage | `{ masks: [number, number][][] }` | `Camera` |
| POST | `/cameras/{id}/calibration/preview` | cameras.manage | `{ floor_id; image_points; floor_points }` | `Calibration` (not saved) |
| PUT | `/cameras/{id}/calibration` | cameras.manage | same | `Camera` (zones' floor polygons recomputed) |
| DELETE | `/cameras/{id}/calibration` | cameras.manage | | `Camera` |
| POST | `/cameras/{id}/reset-reference` | cameras.manage | | `{ ok: boolean }` (accept current view after a "moved" alert) |

Calibration warnings are added when `rmse_m > 0.5`, when any point error is greater than 1 m, when
there are fewer than 5 points ("add a 5th point to verify"), or when the points cover less than 20 % of
the frame.

## 5. Zones (CV-FR-10..15) and shifts (CV-FR-12)

```ts
type ZoneType = "work" | "counter" | "queue" | "seating" | "entrance_line" | "staff_only" | "restricted" | "break_room" | "device";
interface Zone {
  id: UUID; store_id: UUID; camera_id: UUID; name: string; type: ZoneType; version: number;
  points: [number, number][];   // polygon, or [A, B] for entrance_line (normalized)
  in_side: "left" | "right"; counting_group: string | null; capacity: number | null; role: string | null;
  is_table: boolean; seats: number | null; phone_exempt: boolean; color: string;   // "#RRGGBB"
  floor_points: [number, number][] | null; area_m2: number | null; active: boolean;
  created_at: ISODate; updated_at: ISODate;
}
interface ZoneCreate { camera_id: UUID; name: string; type: ZoneType; points: [number, number][]; in_side?; counting_group?; capacity?; role?; is_table?; seats?; phone_exempt?; color? }
type ZoneUpdate = Partial<Omit<ZoneCreate, "camera_id">>;   // changing points/type/in_side creates a new version
interface ZoneVersion { version: number; points: [number, number][]; valid_from: ISODate; valid_to: ISODate | null; created_by: string | null }
interface ZoneTemplate { id: UUID; name: string; source_camera_id: UUID | null; zones: ZoneTemplateItem[]; created_at: ISODate }
type ZoneTemplateItem = Omit<ZoneCreate, "camera_id">;
interface Shift {
  id: UUID; store_id: UUID; name: string; role: string; zone_ids: UUID[]; days: number[];
  start: LocalTime; end: LocalTime; breaks: { start: LocalTime; end: LocalTime }[]; required_staff: number; active: boolean;
}
type ShiftCreate = Omit<Shift, "id" | "active"> & { active?: boolean };
```

| Method | Path | Permission | Body / Query | Response |
| --- | --- | --- | --- | --- |
| GET | `/zones?store_id=&camera_id=&include_inactive=false` | any | | `Zone[]` |
| POST | `/zones` | zones.manage | `ZoneCreate` | `Zone` (400 `invalid_geometry` with message) |
| GET / PATCH / DELETE | `/zones/{id}` | read any / write zones.manage | `ZoneUpdate` | `Zone` / 204 (soft delete: `active=false`, version closed) |
| GET | `/zones/{id}/versions` | any | | `ZoneVersion[]` (newest first) |
| GET | `/zone-templates` | zones.manage | | `ZoneTemplate[]` |
| POST | `/zone-templates` | zones.manage | `{ name; camera_id }` (snapshot of camera's active zones) | `ZoneTemplate` |
| POST | `/zone-templates/{id}/apply` | zones.manage | `{ camera_id; replace_existing?: boolean }` | `Zone[]` |
| DELETE | `/zone-templates/{id}` | zones.manage | | 204 |
| GET | `/shifts?store_id=` | any | | `Shift[]` |
| POST | `/shifts` | shifts.manage | `ShiftCreate` | `Shift` (zones must be work/counter zones of the store) |
| PATCH / DELETE | `/shifts/{id}` | shifts.manage | partial | `Shift` / 204 |

## 6. Rules (CV-FR-80, 81, 86)

`RuleSpec` is exactly `cctv_contracts.rules.RuleSpec` serialized to JSON. Metric catalog entries are
`MetricSpec.to_dict()` and templates are `RuleTemplate.to_dict()`.

```ts
interface Rule extends RuleSpec {
  id: UUID; org_id: UUID; store_id: UUID | null;   // null = applies to all stores in scope.store_ids / org
  version: number; created_at: ISODate; updated_at: ISODate; created_by: string | null;
  description_text: string;   // describe_rule() in the request locale
  stats: { events_7d: number; precision_30d: number | null };
}
interface RuleCatalog {
  subjects: string[]; operators: { value: string; label_en: string; label_id: string }[];
  metrics: MetricSpecDict[]; templates: RuleTemplateDict[]; channels: AlertChannel[];
  schedule_modes: ("always" | "opening_hours" | "shift" | "custom")[]; zone_types: ZoneType[];
  feature_flags: Record<string, boolean>;   // e.g. { outside_food: false }
}
```

| Method | Path | Permission | Body / Query | Response |
| --- | --- | --- | --- | --- |
| GET | `/rules/catalog` | any | | `RuleCatalog` |
| GET | `/rules?store_id=` | events.view or rules.manage | | `Rule[]` (store-specific + org-wide applicable) |
| POST | `/rules` | rules.manage | `RuleSpec & { store_id: UUID \| null }` | `Rule` (audited `rule.create`) |
| GET | `/rules/{id}` | events.view or rules.manage | | `Rule` |
| PATCH | `/rules/{id}` | rules.manage | `Partial<RuleSpec>` (whole object re-validated) | `Rule` (version+1, audited `rule.update`) |
| DELETE | `/rules/{id}` | rules.manage | | 204 (audited `rule.delete`) |
| POST | `/rules/validate` | rules.manage | `{ rule: RuleSpec }` | `{ valid: boolean; errors: string[]; description: string \| null }` |
| POST | `/rules/from-text` | rules.manage | `{ text: string; store_id: UUID; locale?: "id" \| "en" }` | `{ rule: RuleSpec \| null; description: string \| null; source: "gemini" \| "fallback"; warnings: string[] }`. Never saved; the user confirms by POSTing `/rules`. |

## 7. Events, alerts, notifications (CV-FR-83..85, 97)

```ts
type EventStatus = "new" | "acknowledged" | "resolved" | "false_positive";
type MediaStatus = "none" | "pending" | "ready" | "failed";
interface Event {
  id: UUID; store_id: UUID; store_name: string; camera_id: UUID | null; camera_name: string | null;
  zone_id: UUID | null; zone_name: string | null; zone_version: number | null;
  rule_id: UUID | null; rule_name: string | null; type: string; title: string;  // localized
  severity: "critical" | "high" | "medium" | "low"; status: EventStatus;
  subject: string; subject_role: "employee" | "customer" | "unknown" | null; track_id: string | null; person_id: string | null;
  started_at: ISODate; triggered_at: ISODate; ended_at: ISODate | null; duration_seconds: number | null;
  confidence: number; value: boolean | number | string | null; threshold: boolean | number | string | string[] | null;
  peak_value: number | null; bbox: [number, number, number, number] | null;
  clip_status: MediaStatus; snapshot_status: MediaStatus; attributes: Record<string, unknown>;
  received_at: ISODate; acknowledged_at: ISODate | null; acknowledged_by: string | null;
  resolved_at: ISODate | null; resolved_by: string | null; false_positive_reason: string | null; comment_count: number;
}
interface EventDetail extends Event { comments: EventComment[]; alerts: AlertDelivery[]; history: EventHistoryItem[] }
interface EventComment { id: UUID; event_id: UUID; user_id: UUID; user_name: string; body: string; created_at: ISODate }
interface EventHistoryItem { at: ISODate; user_name: string | null; from_status: EventStatus | null; to_status: EventStatus; note: string | null }
interface AlertDelivery {
  id: UUID; event_id: UUID; kind: "opened" | "resolved"; channel: "in_app" | "telegram" | "whatsapp" | "email" | "webhook";
  target_masked: string | null; status: "pending" | "sent" | "failed" | "retrying" | "skipped";
  attempts: number; last_error: string | null; sent_at: ISODate | null; latency_ms: number | null; created_at: ISODate;
}
interface SignedUrl { url: string; expires_at: ISODate }
interface EventStats {
  total: number; by_status: Record<EventStatus, number>; by_type: Record<string, number>; by_severity: Record<string, number>;
  reviewed: number; false_positives: number; precision: number | null;   // (resolved) / (resolved + false_positive)
  mean_ack_seconds: number | null; alert_latency_p95_ms: number | null;
}
interface Notification { id: UUID; event_id: UUID | null; store_id: UUID | null; title: string; body: string; severity: string; created_at: ISODate; read_at: ISODate | null }
```

| Method | Path | Permission | Body / Query | Response |
| --- | --- | --- | --- | --- |
| GET | `/events` | events.view | `store_ids, camera_id, zone_id, type (csv), severity (csv), status (csv), from, to, q (title/zone/camera text), limit, cursor` (sorted `triggered_at` desc) | `Page<Event>` |
| GET | `/events/stats` | events.view | `store_ids, from, to` | `EventStats` |
| GET | `/events/{id}` | events.view | | `EventDetail` |
| POST | `/events/{id}/transition` | events.manage | `{ to: EventStatus; comment?: string; false_positive_reason?: string }` | `Event` (409 `invalid_transition`; false_positive creates a dataset item) |
| POST | `/events/{id}/comments` | events.manage | `{ body: string }` (1..2000 chars) | `EventComment` |
| GET | `/events/{id}/media/{kind}` | clips.view | `kind = clip \| snapshot` | `SignedUrl` (audited `clip.view` / `snapshot.view`; 404 if not ready) |
| POST | `/events/{id}/export` | clips.export | | `SignedUrl` to a zip (clip.mp4, snapshot.jpg, event.json) (audited `clip.export`) |
| GET | `/media/stream/{token}` | token is the capability | `Range` supported | media bytes |
| GET | `/notifications` | any | `unread_only?, limit, cursor` | `Page<Notification>` |
| GET | `/notifications/unread-count` | any | | `{ count: number }` |
| POST | `/notifications/{id}/read` | any | | 204 |
| POST | `/notifications/read-all` | any | | 204 |
| POST | `/tracks/label` | events.manage | `{ store_id; camera_id; track_id; role: "employee" \| "customer"; event_id?: UUID }` | `{ applied_on_edge: boolean; dataset_item_id: UUID }` |

Event titles are built from the metric label, the duration or value, and the zone or camera name. For
example: `"Using phone 3 min · Bar"` / `"Menggunakan ponsel 3 mnt · Bar"`.

## 8. Live view (CV-FR-90) and dashboard (CV-FR-91)

**WebSocket `/live/{camera_id}?token=`** (live.view, audited `live.view` once per session)
- Server → client **binary** message per frame: `[uint32 big-endian N][N bytes UTF-8 JSON LiveFrameMeta][JPEG bytes]`.
- Server → client **text** status: `{ "type": "status", "state": "connecting" | "live" | "edge_offline" | "camera_offline" | "error", "message": string | null, "code": string | null }`.
  `code` is stable (`edge_unavailable`, `edge_timeout`, `camera_offline`, `unknown_camera`, `live_limit`,
  `internal_error`, ...) and `message` is fixed text for it; what the edge box answered is only logged
- Refused connections get `{ "type": "error", "code": "not_found" | "forbidden" | "store_forbidden", "message": string }`
  before the close code (4404 or 4403); an invalid or expired token closes with 4401
- Client → server text: `{ "type": "settings", "fps"?: number, "width"?: number }`.
- The server renews `live_start` every 10 s while connected and stops on disconnect.

```ts
interface StoreDashboard {
  store_id: UUID; as_of: ISODate; edge_online: boolean;
  occupancy: { current: number; capacity: number | null; pct: number | null; peak_today: number; peak_today_at: ISODate | null };
  entries_today: number; exits_today: number; employees_present: number; customers_present: number;
  queues: { zone_id: UUID; zone_name: string; length: number; wait_seconds: number | null }[];
  open_alerts: { total: number; by_severity: Record<string, number> };
  staff_coverage_pct: number | null;   // across work zones with an active shift
  zones: { zone_id: UUID; zone_name: string; type: ZoneType; occupancy: number; employees: number; customers: number; capacity: number | null; pct: number | null }[];
  cameras: { total: number; online: number; degraded: number; offline: number };
  traffic_last_hours: { ts: ISODate; entries: number; exits: number }[];   // last 12 hourly buckets
}
```

| Method | Path | Permission | Response |
| --- | --- | --- | --- |
| GET | `/stores/{id}/dashboard` | events.view or reports.customer | `StoreDashboard` |

**WebSocket `/ws?token=`** (realtime)
- Client → server: `{ "type": "subscribe", "store_ids": UUID[] }`, `{ "type": "ping" }`.
- Server → client: `{ "type": "notification", "data": Notification }`, `{ "type": "event", "data": Event }` (created or updated, subscribed stores only), `{ "type": "dashboard", "store_id": UUID, "data": StoreDashboard }` (every 5 s for subscribed stores), `{ "type": "camera_status", "data": { camera_id, store_id, status, health_flags, last_frame_at } }`, `{ "type": "pong" }`.
- Server → client errors: `{ "type": "error", "code": "invalid_json" | "unknown_message_type", "message": string }`

## 9. Analytics (CV-FR-50..64, 73)

| Method | Path | Permission | Query | Response |
| --- | --- | --- | --- | --- |
| GET | `/analytics/traffic` | reports.customer | `store_ids, from, to, bucket` | `{ bucket; series: { store_id: UUID; points: { ts: ISODate; entries: number; exits: number; employee_entries: number; employee_exits: number }[] }[]; totals: { store_id: UUID; entries: number; exits: number }[] }` |
| GET | `/analytics/occupancy` | reports.customer | `store_id, zone_id?, from, to, bucket` | `{ points: { ts: ISODate; avg: number; max: number }[]; peak: { value: number; ts: ISODate } \| null; capacity: number \| null }` |
| GET | `/analytics/dwell` | reports.customer | `store_id, zone_ids?, from, to, role? (customer)` | `{ zones: { zone_id: UUID; zone_name: string; zone_type: ZoneType; visits: number; median_seconds: number \| null; p90_seconds: number \| null; avg_seconds: number \| null }[] }` |
| GET | `/analytics/heatmap` | reports.customer | `floor_id` or `camera_id`, `from, to, role? (customer \| employee \| all)` | `{ space: "floor" \| "image"; floor_id: UUID \| null; camera_id: UUID \| null; cell_size: number; grid_w: number; grid_h: number; cells: { ix: number; iy: number; value: number; avg_speed: number \| null }[]; max_value: number; total_person_seconds: number; plan_url: string \| null; width_m: number \| null; height_m: number \| null }` |
| GET | `/analytics/queues` | reports.customer | `store_id, zone_id?, from, to, bucket` | `{ zones: { zone_id: UUID; zone_name: string; points: { ts: ISODate; avg_length: number; max_length: number; avg_wait_seconds: number \| null }[] }[] }` |
| GET | `/analytics/peak-days` | reports.customer | `store_id, from, to` | `{ days: { date: LocalDate; weekday: number; entries: number }[]; weekday_avg: { weekday: number; avg_entries: number }[]; peak_hours: { weekday: number; hour: number; avg_entries: number }[] }` |
| GET | `/analytics/tables` | reports.customer | `store_id, from, to` | `{ tables: { zone_id: UUID; zone_name: string; sessions: number; avg_session_seconds: number \| null; occupancy_pct: number \| null; turnover_per_day: number \| null }[] }` |
| GET | `/analytics/kpis` | reports.customer or health.view | `store_id, from, to` | `PilotKpis` |
| GET | `/stores/{id}/manual-counts` | reports.customer | | `ManualCount[]` |
| POST | `/stores/{id}/manual-counts` | events.manage | `{ date: LocalDate; entries: number; note?: string }` | `ManualCount` (upsert per date) |

```ts
interface PilotKpis {   // PRD goals table
  alert_precision: number | null;          // goal ≥ 0.85 (resolved / (resolved + false_positive)) for high+critical
  alert_latency_p95_ms: number | null;     // goal ≤ 10 000 (triggered_at → first successful delivery)
  entry_count_error_pct: number | null;    // goal within ±5 % vs manual counts
  queue_wait_change_pct: number | null;    // goal −15 % (last 7 days vs first 7 days of the range)
  events_total: number; events_reviewed: number;
}
interface ManualCount { id: UUID; store_id: UUID; date: LocalDate; entries: number; auto_entries: number | null; error_pct: number | null; note: string | null; created_by: string | null }
```

## 10. Reports, summaries, chat (CV-FR-92..96)

```ts
type ActivityState = "working" | "walking" | "standing" | "sitting" | "idle" | "eating" | "using_phone" | "outside_zone" | "queueing" | "drinking" | "carrying_food" | "carrying_drink" | "unknown";
interface WorkforceRow {
  key: string; label: string;               // shift id / zone id / date, with display label
  coverage_pct: number | null;              // staff present vs required, during shift
  employee_seconds: number;                 // observed employee-seconds
  state_seconds: Partial<Record<ActivityState, number>>;
  idle_pct: number | null; working_pct: number | null; phone_minutes: number; outside_zone_minutes: number; events: number;
}
interface WorkforceReport { store_id: UUID; from: ISODate; to: ISODate; group_by: "shift" | "zone" | "day"; aggregate_only: boolean; rows: WorkforceRow[]; totals: Omit<WorkforceRow, "key" | "label">; notes: string[] }
interface TimelineTrack { track_key: string; camera_ids: UUID[]; assigned_zone_name: string | null; first_seen: ISODate; last_seen: ISODate; segments: { state: ActivityState; started_at: ISODate; ended_at: ISODate; in_assigned_zone: boolean | null }[] }
interface CustomerReport {
  store_id: UUID; from: ISODate; to: ISODate;
  totals: { entries: number; exits: number; avg_daily_entries: number; median_dwell_seconds: number | null };
  traffic_by_hour: { hour: number; avg_entries: number; total_entries: number }[];   // store-local hour 0..23
  dwell: { zone_id: UUID; zone_name: string; zone_type: ZoneType; visits: number; median_seconds: number | null; p90_seconds: number | null; avg_seconds: number | null }[];
  peak_days: { date: LocalDate; weekday: number; entries: number }[];
  floors: { floor_id: UUID; name: string }[];   // for the heatmap selector
}
interface ComparisonRow { store_id: UUID; store_name: string; region_name: string | null; entries: number; entries_change_pct: number | null; avg_occupancy_pct: number | null; median_dwell_seconds: number | null; avg_queue_wait_seconds: number | null; staff_coverage_pct: number | null; phone_minutes_per_shift: number | null; open_alerts: number; alert_precision: number | null; rank: number }
interface Summary { id: UUID; store_id: UUID; period: "daily" | "weekly"; period_start: LocalDate; period_end: LocalDate; locale: "id" | "en"; headline: string; highlights: string[]; concerns: string[]; recommendations: string[]; source: "gemini" | "template"; model: string | null; created_at: ISODate; metrics: Record<string, unknown> }
interface ChatMessage { role: "user" | "assistant"; content: string }
interface ChatResponse { answer: string; tool_calls: { name: string; arguments: Record<string, unknown>; result_summary: string }[]; source: "gemini" | "fallback"; model: string | null }
```

| Method | Path | Permission | Body / Query | Response |
| --- | --- | --- | --- | --- |
| GET | `/reports/workforce` | reports.workforce | `store_id, from, to, group_by` | `WorkforceReport` (always aggregate; never per-person) |
| GET | `/reports/workforce/timelines` | reports.workforce_individual + org `hr_individual_reports` | `store_id, date: LocalDate, shift_id?` | `{ tracks: TimelineTrack[] }` (403 `individual_reports_disabled`) |
| GET | `/reports/customer` | reports.customer | `store_id, from, to` | `CustomerReport` |
| GET | `/reports/comparison` | reports.comparison | `store_ids?, region_id?, from, to, sort?` | `{ stores: ComparisonRow[] }` |
| GET | `/reports/summaries` | reports.customer or reports.workforce | `store_id, period?, limit?` | `Summary[]` |
| POST | `/reports/summaries/generate` | reports.customer | `{ store_id; period: "daily" \| "weekly"; date?: LocalDate; locale? }` | `Summary` (Gemini, or template fallback) |
| POST | `/chat` | ai.chat | `{ store_id: UUID; messages: ChatMessage[] (≤ 20); locale? }` | `ChatResponse` |

## 11. Administration (CV-FR-100..102), notifications config, health, dataset

```ts
interface UserWithAssignments extends User { assignments: RoleAssignment[] }
interface AuditLog { id: UUID; at: ISODate; user_id: UUID | null; user_email: string | null; action: string; resource_type: string; resource_id: string | null; store_id: UUID | null; ip: string | null; user_agent: string | null; details: Record<string, unknown> }
interface RetentionSettings { raw_video_days: number; event_clips_days: number; structured_events_days: number; analytics_days: number; audit_log_days: number; dataset_days: number }
interface NotificationChannel { id: UUID; store_id: UUID | null; channel: "telegram" | "whatsapp" | "email" | "webhook"; name: string; target_masked: string; enabled: boolean; created_at: ISODate }
interface CameraHealthRow { camera_id: UUID; camera_name: string; store_id: UUID; store_name: string; status: string; input_fps: number | null; analysis_fps: number | null; width: number | null; height: number | null; last_frame_at: ISODate | null; flags: string[]; brightness: number | null; sharpness: number | null; drift_score: number | null; reconnects: number; error: string | null }
interface HealthOverview { stores: { store_id: UUID; store_name: string; edge: EdgeDevice | null; cameras: { total: number; online: number; degraded: number; offline: number }; outbox_depth: number | null; outbox_oldest_age_seconds: number | null; last_seen_at: ISODate | null }[]; alert_latency_p95_ms: number | null; ingest_lag_seconds: number | null }
interface DatasetItem { id: UUID; source: "false_positive" | "role_correction" | "manual"; event_id: UUID | null; store_id: UUID; camera_id: UUID | null; label: string; notes: string | null; status: "pending" | "exported" | "discarded"; has_clip: boolean; has_snapshot: boolean; created_at: ISODate; created_by: string | null; exported_at: ISODate | null }
```

| Method | Path | Permission | Body / Query | Response |
| --- | --- | --- | --- | --- |
| GET | `/users` | users.manage | `q?` | `UserWithAssignments[]` |
| POST | `/users` | users.manage | `{ email; name; locale?; assignments: { role; scope_type; scope_id }[] }` | `UserWithAssignments` (409 `duplicate`) |
| PATCH | `/users/{id}` | users.manage | `{ name?; locale?; is_active? }` | `UserWithAssignments` |
| PUT | `/users/{id}/assignments` | users.manage | `{ assignments: [...] }` | `UserWithAssignments` (cannot remove the last org owner: 409) |
| GET | `/audit-logs` | audit.view | `user_id?, action? (csv), resource_type?, store_id?, from, to, limit, cursor` | `Page<AuditLog>` |
| GET / PUT | `/retention` | read audit.view or retention.manage / write retention.manage | `RetentionSettings` (bounds: raw 1–30, clips 7–365, events 30–1095, analytics 30–1095, audit 90–3650, dataset 30–1095) | `RetentionSettings` |
| GET | `/notification-channels?store_id=` | notifications.manage | | `NotificationChannel[]` |
| POST | `/notification-channels` | notifications.manage | `{ store_id?; channel; name; target; enabled? }` | `NotificationChannel` |
| PATCH / DELETE | `/notification-channels/{id}` | notifications.manage | partial | `NotificationChannel` / 204 |
| POST | `/notification-channels/{id}/test` | notifications.manage | | `{ ok: boolean; error: string \| null }` |
| GET | `/health/overview` | health.view | `store_ids?` | `HealthOverview` |
| GET | `/health/cameras` | health.view | `store_ids?` | `CameraHealthRow[]` |
| GET | `/dataset/items` | dataset.manage | `status?, source?, store_id?, limit, cursor` | `Page<DatasetItem>` |
| PATCH | `/dataset/items/{id}` | dataset.manage | `{ status?; label?; notes? }` | `DatasetItem` |
| POST | `/dataset/export` | dataset.manage | `{ item_ids?: UUID[]; format: "cvat_video" \| "coco" }` | `SignedUrl & { count: number }` (audited `dataset.export`) |

## 12. Edge-facing endpoints (device token)

| Method | Path | Body | Response |
| --- | --- | --- | --- |
| GET | `/edge/config` | header `If-None-Match: "<version>"` | `EdgeConfig` (header `ETag: "<version>"`) or 304 |
| POST | `/edge/ingest` | `IngestBatch` | `IngestResult` |
| POST | `/edge/events/{event_id}/media` | multipart: `event` (JSON `EventMessage`), `clip` (video/mp4, ≤ 50 MB, optional), `snapshot` (image/jpeg, ≤ 5 MB, optional) | `{ clip_status: MediaStatus; snapshot_status: MediaStatus }` |

Media uploads may arrive before the event message. The backend upserts the event from the embedded
`EventMessage`. The store in the token must match `store_id`, otherwise the request gets 403.

## 13. Infrastructure endpoints

`GET /healthz` (liveness) · `GET /readyz` (DB, NATS, storage) · `GET /metrics` (Prometheus).
