# Store Vision — web app

React web app of the retail / café CCTV AI product (PRD 1 "Store & Workforce Vision") for store
managers, area managers, HR, owners and admins. It talks to the FastAPI backend through the binding
contract in [`../docs/api.md`](../docs/api.md) (REST + two WebSockets) and is fully bilingual
(Bahasa Indonesia by default, English).

## Quick start

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173 — proxies /api (REST + WebSockets) to http://localhost:8000
```

Other scripts:

| Command | What it does |
| --- | --- |
| `npm run typecheck` | `tsc --noEmit` for the app (strict) and for `vite.config.ts` |
| `npm run test` | Vitest unit/component tests (jsdom) |
| `npm run test:watch` | Vitest in watch mode |
| `npm run build` | type-check, then production build into `dist/` |
| `npm run preview` | serve `dist/` on http://localhost:4173 (same `/api` proxy) |

### Configuration

| Variable | Default | Used by |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `/api/v1` | the bundle (build time). Relative = same origin. An absolute URL (`https://api.example.com/api/v1`) also works; WebSocket URLs are derived from it. |
| `VITE_DEV_PROXY_TARGET` | `http://localhost:8000` | `npm run dev` / `npm run preview` proxy target |

Copy `.env.example` to `.env.local` to override locally.

### Authentication

On start the app calls `GET /auth/config`:

- **`oidc`** — Keycloak, Authorization Code + PKCE via `oidc-client-ts`. Redirect URI
  `${origin}/auth/callback`, silent-renew page `${origin}/auth/silent-callback`, post-logout redirect
  `${origin}`, scope `openid profile email`, automatic silent renew (refresh token). On a `401` the
  client tries one silent renew and otherwise redirects to sign-in. Register these URIs (and the web
  origin) on the Keycloak client.
- **`dev`** — a development sign-in page with an e-mail field and one-click demo users
  (`owner@`, `area.manager@`, `manager.kemang@`, `manager.senopati@`, `hr@`, `analyst@`, `admin@demo.local`)
  using `POST /auth/dev-login`. The token is kept in `sessionStorage`.

After sign-in `GET /me` provides the user, organization, role assignments, org-level and per-store
permissions and the accessible stores. Users without any permission see a "No access yet" page.
Navigation and routes are permission-aware (`can(permission, storeId?)`).

## Docker

```bash
docker build -t store-vision-web ./frontend          # optional: --build-arg VITE_API_BASE_URL=/api/v1
docker run -p 8080:80 store-vision-web
```

The image is a two-stage build (Node 24 → nginx 1.29). `nginx.conf` serves the SPA with history
fallback, proxies `/api/` to `http://backend-api:8000` (WebSocket upgrades for `/api/v1/ws` and
`/api/v1/live/`, unbuffered streaming for `/api/v1/media/`), gzips text assets, caches hashed
`/assets/*` for a year and never caches `index.html`. `/healthz` answers locally for container
health checks. The backend host is resolved per request through Docker's embedded DNS
(`resolver 127.0.0.11`), so nginx starts before the backend and follows container restarts; adjust
the `resolver` / `$backend_api` lines when running outside a Docker network.

## Features

| Area | Route | Requirement |
| --- | --- | --- |
| Store dashboard (live KPIs, zones, traffic, latest events, edge-offline banner) | `/dashboard` | CV-FR-91 |
| Live view (1 / 2×2 / 3×3 grid, per-camera WebSocket, zone + person overlays) | `/live` | CV-FR-90 |
| Events & alerts (filters, realtime list, detail with media, workflow, comments, deliveries, label correction, export) | `/events`, `/events/:id` | CV-FR-83/84/97 |
| Cameras (add by URL with probe or ONVIF discovery, edit, privacy masks, floor calibration, health) | `/cameras`, `/cameras/:id` | CV-FR-01..05 |
| Zone editor (polygons, counting lines, validation, versions, templates) | `/zones` | CV-FR-10..15 |
| Shifts (weekly timeline, overnight shifts, breaks) | `/shifts` | CV-FR-12 |
| Rules (list, template gallery, visual builder, live validation, natural-language rules) | `/rules`, `/rules/new`, `/rules/:id` | CV-FR-80/81/86 |
| Workforce report (aggregate; individual timelines only when HR policy allows) | `/reports/workforce` | CV-FR-92/33 |
| Customer report (traffic, dwell, peak days, occupancy, queues, tables, heatmap) | `/reports/customer` | CV-FR-93/60–64/73 |
| Multi-store comparison (sortable, outliers) | `/reports/comparison` | CV-FR-94 |
| Daily / weekly summaries | `/reports/summaries` | CV-FR-95 |
| Pilot KPIs vs PRD goals (+ manual entry counts) | `/reports/kpis` | PRD goals |
| Ask the store (chat) | `/ask` | CV-FR-96 |
| Users, audit log, retention, organization, notification channels, stores & floors & edge devices, health, dataset | `/admin/*` | CV-FR-100..102, 82, 85 |

## Project structure

```
src/
  api/          typed API layer: client (ApiError, auth + Accept-Language, URLs), types, query keys,
                one module per domain with endpoint functions and React Query hooks
  contracts/    TypeScript mirror of contracts/cctv_contracts (enums, rules, schedule, geometry, messages)
  app/          App composition, routes, navigation/permissions, shell (sidebar, top bar, notifications),
                theme, language, store selection
  auth/         Auth provider (OIDC / dev), /me + permission helpers, dev login page
  realtime/     shared /ws connection (reconnect, resubscribe, cache updates)
  components/   design system (ui/*), status badges, date/time, multi-select, date range picker,
                charts helpers, shape editor (zones, privacy masks), media stage
  features/     one folder per feature area (pages + feature components + tests)
  i18n/         i18next setup, id.json / en.json
  lib/          pure utilities with unit tests: geometry, homography, live frame parser, formatting,
                timezones, date ranges, rule builder, backoff, palette, storage, hooks
  styles/       design tokens (light + dark), base, components, layout, editors
```

### Conventions

- **Design system**: hand-written CSS with custom properties (`styles/tokens.css`), light and dark
  themes (follows `prefers-color-scheme`, overridable from the top bar, applied before first paint).
  Status is never conveyed by colour alone (icon + text). Charts use a colour-vision-safe categorical
  palette in a fixed order and every chart has a table view.
- **Data**: React Query everywhere; WebSocket messages update the cache (`event`, `notification`,
  `dashboard`, `camera_status`). Changing the language refetches server-generated (localized) text.
- **Time zones**: all timestamps are rendered in the store's IANA timezone with `Intl`
  (`components/DateTime.tsx`, `lib/format.ts`, `lib/time.ts`); date presets are computed in the store
  timezone.
- **Errors**: every non-2xx response becomes an `ApiError` (`status`, `code`, `message`, `details`)
  from the server's `{ error: { code, message, details } }` body; views show the server message with
  a retry button, and 403 renders a friendly "no access" state.
- **Accessibility**: labelled controls, visible focus, keyboard support in editors (shape editor:
  arrows nudge, `[`/`]` select vertices, Delete, Enter, Esc), `aria-live` for realtime counters,
  responsive down to 360 px.

## Tests

`npm run test` covers the pure logic and shared pieces, including:

- geometry port (point-in-polygon, simple polygon, area, polygon/line validation mirroring the backend)
- homography (apply / invert / DLT estimate / projected floor grid)
- live frame parser (`[uint32 BE len][LiveFrameMeta JSON][JPEG]`) and status messages
- formatting per locale and timezone, date range presets, backoff
- rule builder logic (operators per value type, threshold coercion, metric filtering by subject and
  feature flags, validation, `describe_rule` parity with the backend)
- permissions, i18n parity (identical `id`/`en` key sets, no empty strings, every key used in the code
  exists) and feature-level helpers/components
- feature models: zone editor (draft → create/diff payloads, reducer, version flag), rule editor
  reducer, event URL filters and realtime list inserts, dashboard model, live view stream reducer and
  overlays, shift timeline (overnight split), calibration pairs, privacy masks, heatmap grid, report
  series, chat history and the admin helpers (assignments, audit, channels, dataset, floors, health,
  opening hours, organization settings, retention, stores)

See [`API_NOTES.md`](API_NOTES.md) for assumptions about, and gaps in, the API contract.
