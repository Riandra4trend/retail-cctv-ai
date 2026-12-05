# Store Vision web app

React web app of the retail / café CCTV AI product (PRD 1 "Store & Workforce Vision") for store
managers, area managers, HR, owners and admins. It talks to the FastAPI backend through the binding
contract in [`../docs/api.md`](../docs/api.md) (REST + two WebSockets) and is fully bilingual
(Bahasa Indonesia by default, English).

## Quick start

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173, proxies /api (REST + WebSockets) to http://localhost:8000
```

Other scripts:

| Command | What it does |
| --- | --- |
| `npm run typecheck` | `tsc --noEmit` for the app (strict), for `vite.config.ts` + `build/`, and for the Cloudflare Worker (`worker/`) |
| `npm run test` | Vitest unit/component tests (jsdom), including the Worker and the build helpers |
| `npm run test:watch` | Vitest in watch mode |
| `npm run lint` | Biome on the files that already follow the shared standard (listed in `biome.json`) |
| `npm run build` | type-check, then production build into `dist/` (with `health.json`) |
| `npm run preview` | serve `dist/` on http://localhost:4173 (same `/api` proxy) |
| `npm run preview:worker` | build, then run the Cloudflare Worker and assets locally with `wrangler dev` |
| `npm run deploy:check` | build, then bundle the Worker without uploading (`wrangler deploy --dry-run`) |
| `npm run deploy` | build, then deploy to Cloudflare (`wrangler deploy`) |

### Configuration

| Variable | Default | Used by |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `/api/v1` | the bundle (build time). Relative = same origin. An absolute URL (`https://api.example.com/api/v1`) also works; WebSocket URLs are derived from it. |
| `VITE_DEV_PROXY_TARGET` | `http://localhost:8000` | `npm run dev` / `npm run preview` proxy target |
| `VITE_LOG_LEVEL` | `info` in production, `debug` otherwise | browser console logging (`debug`, `info`, `warn`, `error`, `silent`) |
| `APP_VERSION` | the root `package.json` version | build time; overrides the version when the root is outside the build context (Docker) |

Copy `.env.example` to `.env.local` to override locally.

### Authentication

On start the app calls `GET /auth/config`:

- **`oidc`**: Keycloak, Authorization Code + PKCE via `oidc-client-ts`. Redirect URI
  `${origin}/auth/callback`, silent-renew page `${origin}/auth/silent-callback`, post-logout redirect
  `${origin}`, scope `openid profile email`, automatic silent renew (refresh token). On a `401` the
  client tries one silent renew and otherwise redirects to sign-in. Register these URIs (and the web
  origin) on the Keycloak client.
- **`dev`**: a development sign-in page with an e-mail field and one-click demo users
  (`owner@`, `area.manager@`, `manager.kemang@`, `manager.senopati@`, `hr@`, `analyst@`, `admin@demo.local`)
  using `POST /auth/dev-login`. The token is kept in `sessionStorage`.

After sign-in `GET /me` provides the user, organization, role assignments, org-level and per-store
permissions and the accessible stores. Users without any permission see a "No access yet" page.
Navigation and routes are permission-aware (`can(permission, storeId?)`).

## Docker

```bash
docker build -t store-vision-web --build-arg APP_VERSION=<root version> ./frontend
docker run -p 8080:80 store-vision-web
```

The image is a two-stage build (Node 24 → nginx 1.29). `nginx.conf` serves the SPA with history
fallback, proxies `/api/` to `http://backend-api:8000` (WebSocket upgrades for `/api/v1/ws` and
`/api/v1/live/`, unbuffered streaming for `/api/v1/media/`), gzips text assets, caches hashed
`/assets/*` for a year and never caches `index.html`. `/healthz` answers locally for container
health checks and `/health` returns the versioned `health.json`. `/api/v1/metrics` is not proxied.
Every response carries `X-Robots-Tag: noindex`. The backend host is resolved per request through
Docker's embedded DNS (`resolver 127.0.0.11`), so nginx starts before the backend and follows
container restarts; adjust the `resolver` / `$backend_api` lines when running outside a Docker network.

The access log is one JSON line per request on stdout (`ts`, `level`, `event`, `service`,
`version`, `env`, `request_id`, `method`, `path`, `status`, durations). It records `$uri`, never the
query string (WebSocket URLs carry the access token there), and masks signed media tokens. A
well-formed `X-Request-ID` from the client is kept, otherwise nginx makes one, and it is passed to
the API.

## Cloudflare

Production serves the SPA from Cloudflare Workers static assets at `retail.weaveward.com`
(`wrangler.jsonc`). The API, Keycloak and media stay in an Indonesian region or on premises (UU PDP,
see `docs/runbook.md` and `docs/privacy-dpia.md`) behind a Cloudflare Tunnel; Workers cannot run the
backend.

- `worker/index.ts` runs first for `/api/*` and `/health`. It proxies HTTP and WebSocket requests to
  `API_ORIGIN`, sets `X-Forwarded-For` / `X-Real-IP` from `CF-Connecting-IP`, keeps or creates an
  `X-Request-ID`, refuses `/api/v1/metrics`, and answers
  `{"error":{"code":"service_unavailable","message":…,"request_id":…}}` with status 503 when the origin
  is unset, unreachable or answers with a proxy error page (502/503/504, 52x)
- Everything else is a static asset with the single-page-application fallback. `public/_headers`
  carries the nginx security headers plus `X-Robots-Tag: noindex, nofollow`; `public/robots.txt`
  disallows all crawlers, because this is a private, login-gated surveillance dashboard
- The Worker logs one JSON line per API request (path only, media tokens masked) with
  `service: retail-cctv-web-gateway`; invocation logs are off and query strings are redacted in
  Workers observability so access tokens never reach Cloudflare's log storage
- `vars` in `wrangler.jsonc`: `API_ORIGIN` (the Tunnel hostname of the API, scheme and host only),
  `ENVIRONMENT` and optionally `LOG_LEVEL`. For `npm run preview:worker` copy `.dev.vars.example` to
  `.dev.vars`

Before the first deploy:

1. Run `npx wrangler login` with the Cloudflare account that owns the `weaveward.com` zone
2. Publish the API through the Tunnel at the hostname in `API_ORIGIN` and point `PUBLIC_KEYCLOAK_URL`
   at the public Keycloak hostname
3. Add `https://retail.weaveward.com/*` to the redirect URIs and `https://retail.weaveward.com` to the
   web origins of the Keycloak client `cctv-web`, and set the backend's `CCTV_PUBLIC_WEB_URL`
4. `npm run deploy:check`, then `npm run deploy`; `curl https://retail.weaveward.com/health` names the
   deployed version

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
- **Errors**: every non-2xx response becomes an `ApiError` (`status`, `code`, `message`, `details`,
  `requestId`) from the server's `{ error: { code, message, details, request_id } }` body. A proxy
  or Cloudflare error page (5xx, 52x) becomes `service_unavailable` and a success body that is not
  JSON becomes `invalid_response`. Server failures show translated copy plus "Reference: <request
  id>", never the server's or the browser's exception text; 4xx envelopes still show the server
  message; 403 renders a friendly "no access" state. When the API cannot be reached at start-up the
  app shows a dedicated "service unavailable" screen (or "you're offline") that retries on its own
  when the connection returns
- **Logging**: `lib/logger.ts` writes structured lines (`level`, `event`, `service`, `version`,
  `env`, fields) to the console, JSON in production and readable in development, with secrets,
  tokens, e-mail addresses and phone numbers redacted (`lib/redact.ts`). Repeating failures are
  throttled. The release version comes from the root `package.json` through Vite `define`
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
