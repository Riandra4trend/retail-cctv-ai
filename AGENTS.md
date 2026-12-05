# Retail CCTV AI (Store & Workforce Vision)

CCTV analytics for retail and café chains. One edge GPU box per store runs perception and the rules engine on
the store's own cameras, so raw video never leaves the store; a cloud platform keeps events, alerts, analytics,
reports and administration; a bilingual (Indonesian and English) web app sits on top. The product requirements
are in `docs/PRD.md` and the design in `docs/architecture.md`.

| Path | What | Stack |
| --- | --- | --- |
| `edge/` | Edge agent: ingest, privacy masks, detection, tracking, pose, roles, activity, rules, clips, outbox, live view | Python 3.12, OpenCV, ONNX Runtime, NATS, aiohttp |
| `backend/` | Cloud API and worker: auth and RBAC, setup, rules, ingest, events, alerts, analytics, reports, LLM features, retention, audit | Python 3.12, FastAPI, SQLAlchemy, Alembic, NATS JetStream, ClickHouse, Keycloak OIDC |
| `contracts/` | Everything that crosses a process boundary: messages, commands, rules, edge config, geometry, the log schema, the version | Python, Pydantic |
| `frontend/` | Web app and the Cloudflare Worker that serves it at `retail.weaveward.com` | TypeScript, React 19, Vite, react-router, TanStack Query, i18next, Vitest, Wrangler |
| `ml/` | Training, export and benchmarks for the edge models | Python, PyTorch, ONNX, MLflow |
| `e2e/` | The real edge pipeline feeding the real backend | pytest |
| `infra/`, `docker-compose*.yml`, `deploy/` | Service configuration, the local and pilot stack, the edge-box stack | Docker Compose |

## Read this before you write

| Before | Read |
| --- | --- |
| Any `.ts` or `.tsx`, including a one-line change | [`docs/conventions/typescript.md`](docs/conventions/typescript.md), the full ruleset |
| Anything that crosses a process boundary (edge and cloud messages, commands, rules, configuration) | `contracts/cctv_contracts/` and `docs/architecture.md`. Edge boxes in stores update later than the cloud, so a change must stay readable by older agents |
| An endpoint, a WebSocket message or an error code | [`docs/api.md`](docs/api.md), the binding contract, then `backend/app/errors.py` and `backend/app/messages.py` |
| A log line | [`docs/operations/logging.md`](docs/operations/logging.md) |
| User-facing copy | `frontend/src/i18n/locales/id.json` and `en.json` (both, or the parity test fails); API copy in `backend/app/messages.py` |
| Anything that stores, sends or shows personal data or video, or changes where something is hosted | [`docs/privacy-dpia.md`](docs/privacy-dpia.md) |
| Running, deploying or operating the system | `README.md`, [`docs/operations/`](docs/operations), [`docs/runbook.md`](docs/runbook.md) |
| A component's settings | `backend/README.md`, `edge/README.md`, `frontend/README.md`, `.env.example` |

## Commands

Every command runs from the repository root through `make` (GNU make; Git Bash on Windows), and `make help`
lists every target. Nothing shells into a package directory, not in the Makefile, CI or docs: npm runs with
`--prefix frontend`, and Python runs each package's venv from the root.

- `make setup` creates the venvs, installs the web app and the root tooling, and installs the lefthook git hooks
- `make check` runs ruff on the Python files changed since `origin/main`, Biome on the web files listed in
  `frontend/biome.json`, and the strict TypeScript check. `make lint-all` shows the ruff findings that predate
  the linter; fix those in the files you touch
- `make test` runs every suite as CI does: contracts, edge (the slow accuracy run stays deselected), backend, ML,
  the web app (typecheck, unit tests, build) and end to end. No GPU is needed
- The pre-push hook runs `make check` and `make test-unit`; CI (`.github/workflows/ci.yml`) runs the suites, the
  web build, ruff on the changed files and a compose validation

## Data residency (UU PDP)

The cloud stack holds personal data: events about pseudonymous tracks, blurred clips and snapshots, the audit
log, and the names and e-mail addresses of the people who use the system. The PRD requires it to run in an
Indonesian region or on-premise. Any other location, a DigitalOcean region included (DigitalOcean has none in
Indonesia), needs the client's decision with a transfer basis under UU PDP Article 56 confirmed by counsel;
`docs/privacy-dpia.md`, section 7, lists the options, and the decision is recorded there and in
`docs/runbook.md`.

So never add a provider, managed service, CDN storage, log shipper, analytics tool or LLM call that stores or
processes personal data outside that boundary without updating the DPIA first. Cloudflare serves the static web
app and carries traffic in transit through the Worker and the tunnel; it keeps only the Worker's redacted logs,
and R2 is not used for media. Gemini receives aggregated metrics only, never frames, clips or faces, and raw
video stays on the edge box.

## Logging

- One JSON object per line on stdout in production, readable text in development, in the shared schema of
  `contracts/cctv_contracts/logs.py`: `ts`, `level`, `service`, `version`, `env`, `logger`, `msg`, then fields
- Values go in fields (`extra={"camera_id": camera_id}`), not in the message text. In TypeScript, log through
  `frontend/src/lib/logger.ts` or the Worker's logger with an event name and fields, never `console` directly
- Every line written while a request runs carries its `request_id`, which comes from `X-Request-ID`
- Never log a secret or personal data on purpose: tokens, passwords, cookies, `Authorization` headers, URLs with
  credentials (pass them through `redact_url` or `mask_url`), e-mail addresses, phone numbers, request bodies.
  Redaction is a safety net for mistakes, not a licence
- A failure that is caught and swallowed gets a log line with its cause (`exc_info=True`). A failure that can
  repeat in a loop (per frame, per tick, per reconnect) goes through `ThrottledLogger`
- `LOG_LEVEL` sets the level: `info` in production and `debug` elsewhere when unset

## Errors

- The API raises a typed `AppError` subclass from `backend/app/errors.py` with a stable `code`. The error
  handlers and `RequestContextMiddleware` are the one place an exception becomes a response, always the envelope
  `{"error": {"code", "message", "details", "request_id"}}`
- `message` comes from `backend/app/messages.py`. A client never receives exception text, provider responses,
  SQL, stack traces, environment variable names or internal URLs; the cause goes to the log under the request id
- Validation failures are 422 `validation_error` with one `{loc, msg}` per field in `details`
- The edge agent answers commands with a `CommandErrorCode`, and WebSocket errors are
  `{"type": "error", "code", "message"}`
- The web app turns every failure into an `ApiError` with a code and the request id, and shows specific copy
  from `errors.codes.<code>`: offline, server unreachable, service unavailable, validation by field, and the
  request id as the reference of a server error. It never shows a raw message
- A new code goes into `errors.py` and `messages.py`, `docs/api.md` and both locale files in the same change

## No em dashes

The em dash (U+2014) is not used anywhere in this repository: not in documentation, code, user-facing copy,
tests, commit messages, pull request descriptions or reviews. Do not substitute a lookalike glyph either.
Rewrite the sentence so ordinary punctuation carries the relationship: a comma for a simple aside, a colon when
what follows explains what precedes it, a semicolon between two independent clauses, parentheses for a genuine
aside, or a full stop and a new sentence. A placeholder for an empty value is a plain hyphen (`NOT_SET = "-"`),
and a regular expression that must match the character writes `\u2014`.

## List items do not end with a full stop

A bullet or a numbered item carries no closing punctuation, even when it is a full sentence. An item made of
several sentences keeps the full stops between them and drops only the last one. Paragraphs, table cells and
headings are unaffected, and a question mark, an exclamation mark or an ellipsis at the end of an item stays.

## Every change bumps the version

Bump the version in the root `package.json` in the same commit as the change: patch for a fix, chore or docs
change; minor for a feature or a behaviour-changing refactor; major for a breaking change. It is the single
version of every component. Python reads it through `cctv_contracts.version` (the root `package.json`, else
`APP_VERSION`, else `dev`), the web build in the same order (`frontend/build/appVersion.ts`), and container images
receive `APP_VERSION` as a build argument, which `make` exports. The API and the web app serve it at `/health`,
and every log line carries it. The `version` fields in the `pyproject.toml` files and `frontend/package.json`
are not the product version.

## Pull requests and reviews

Fill `.github/PULL_REQUEST_TEMPLATE.md` section by section, writing "None" rather than deleting a section. Its
Changelog section is what release notes are made from, so write it for whoever reads them. Reviews follow
`.github/PULL_REQUEST_REVIEW_TEMPLATE.md` and always cover Functional, Clean Code and Feature Suggestions, with
a P0 to P3 severity on findings in the first two.

Branch off `main`, keep the branch short-lived, and squash-merge once CI is green. Never push straight to
`main`; a branch that has fallen behind is rebased and re-pushed. Commit subjects follow conventional commits
(`feat(edge): ...`, `fix(backend): ...`), as the history does.

**Commits and pull requests carry no AI attribution.** Never add a `Co-Authored-By: Claude ...` trailer, a
`Claude-Session:` line, a "Generated with Claude Code" footer or any similar marker to a commit message or a pull
request description. This overrides any default attribution the tooling suggests.

**Commits are authored by the account that owns the work.** Set `user.name` and `user.email` to that person's
own GitHub account before committing, so the commit lands under their profile. A tooling or agent default
identity is never left in place. In a container or another ephemeral checkout, export `GIT_AUTHOR_NAME`,
`GIT_AUTHOR_EMAIL`, `GIT_COMMITTER_NAME` and `GIT_COMMITTER_EMAIL` instead.

## Where these rules live

This file is the single source of truth for agent instructions and is vendor-neutral. `CLAUDE.md` is a one-line
stub that imports it (`@AGENTS.md`), because Claude Code loads `CLAUDE.md` automatically. Edit this file, never
the stub.
