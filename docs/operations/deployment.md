# Deployment

The web app runs on Cloudflare at `retail.weaveward.com`. Everything that stores personal data (the API and
worker, PostgreSQL, ClickHouse, NATS, Keycloak and the object store) runs on one host whose location is a
UU PDP decision, and that host is reached only through a Cloudflare Tunnel. Raw video never leaves the edge
box in the store.

**Nothing here chooses the host.** The PRD requires hosting in an Indonesian region, and
[`../privacy-dpia.md`](../privacy-dpia.md), section 7, compares the options: a cloud VM in Jakarta, an
on-premise server run by the client, or a DigitalOcean Droplet in Singapore, which needs a confirmed transfer
basis because DigitalOcean has no Indonesian region. The steps below are the same for all three: a Linux host
with Docker Compose, the stack from this repository, and `cloudflared`. DigitalOcean App Platform does not fit
on its own, because NATS JetStream, ClickHouse, Keycloak and the object store need persistent disks.

None of this has been rehearsed yet, and the Docker images have not been built on this machine. Treat the
snippets as the specification and test them on a staging host first.

## Topology

| Hostname | Served by | Reaches |
| --- | --- | --- |
| `retail.weaveward.com` | Cloudflare Worker `retail-cctv-web` with static assets (`frontend/wrangler.jsonc`) | The single-page app from `frontend/dist`, `/health` with the web build version, and `/api/*` proxied to `API_ORIGIN` |
| `retail-api.weaveward.com` | Cloudflare Tunnel, proxied | `http://backend-api:8000` (REST and WebSockets). Edge boxes use it for configuration, HTTPS ingest and media uploads |
| `retail-auth.weaveward.com` | Cloudflare Tunnel, proxied | `http://keycloak:8080`, sign-in pages and OIDC endpoints of realm `cctv` only |
| `retail-nats.weaveward.com` | DNS only | NATS on port 4222 with TLS, for edge boxes (see [Edge boxes and NATS](#edge-boxes-and-nats)) |

```
browser  --HTTPS-->  retail.weaveward.com        Worker: static files, /health, /api/* proxy (HTTP and WebSocket)
                              |
                              v
                     retail-api.weaveward.com   --Cloudflare Tunnel-->  cloudflared --> backend-api:8000
browser  --HTTPS-->  retail-auth.weaveward.com  --Cloudflare Tunnel-->  cloudflared --> keycloak:8080
edge box --HTTPS-->  retail-api.weaveward.com   (config, events, media)
edge box --TLS---->  retail-nats.weaveward.com:4222 (DNS only) --> nats:4222
```

The names are single-level on purpose: Cloudflare's Universal SSL certificate covers `weaveward.com` and
`*.weaveward.com` only, so a name such as `api.retail.weaveward.com` would need an advanced certificate.

The browser talks to one origin. The Worker forwards `/api/*` to `API_ORIGIN`, keeps the caller's
`X-Request-ID` (or uses the `cf-ray` value), passes the client IP from `CF-Connecting-IP`, answers 404 for
`/api/v1/metrics`, adds `X-Robots-Tag: noindex, nofollow`, and turns an unreachable origin or a Cloudflare error
page into the `service_unavailable` envelope. Because it is same-origin, the web app is built with the default
`VITE_API_BASE_URL=/api/v1` and needs no CORS.

## The host

1. A Linux VM or server with Docker Engine and the Compose plugin (2.24 or newer, for `!override`), an
   encrypted disk sized for ClickHouse and 90 days of clips, automatic security updates and SSH with keys only
2. A firewall that allows SSH and nothing else, plus TCP 4222 only if edge boxes connect to NATS directly.
   `cloudflared` connects out to Cloudflare, so the API and Keycloak need no inbound port, and compose binds
   every port of the cloud services to 127.0.0.1
3. A clone of this repository at the release tag, a `.env` from `.env.example` with the production values
   below, and the production overrides in `docker-compose.override.yml` on the host, which compose loads
   automatically and git ignores
4. Start it with the version baked into the images:

   ```sh
   export APP_VERSION=$(python3 -c "import json; print(json.load(open('package.json'))['version'])")
   docker compose up -d --build
   docker compose ps
   ```

   Never start the `demo` profile on this host: it seeds demo data and starts edge agents with known tokens

### Production values in `.env`

| Variable | Value | Why |
| --- | --- | --- |
| `CCTV_ENV` | `production` | The API refuses to start with `AUTH_MODE=dev` or a weak `CCTV_SECRET_KEY` |
| `AUTH_MODE` | `oidc` | |
| `PUBLIC_WEB_URL` | `https://retail.weaveward.com` | Links in alerts, and the base of signed media URLs |
| `PUBLIC_KEYCLOAK_URL` | `https://retail-auth.weaveward.com` | The API expects `iss` to be `https://retail-auth.weaveward.com/realms/cctv`, and the web app signs in there |
| `CORS_ORIGINS` | `https://retail.weaveward.com` | Drops the localhost origins the default adds |
| `LOG_LEVEL`, `LOG_JSON` | `INFO`, `true` | One JSON object per line ([logging.md](logging.md)) |
| `CCTV_SECRET_KEY` | `openssl rand -hex 32` | Signs media tokens and encrypts camera credentials |
| `POSTGRES_PASSWORD`, `CLICKHOUSE_PASSWORD` | random | Set them before the first start: the databases keep the password they were created with |
| `S3_ACCESS_KEY`, `S3_SECRET_KEY` | random | The same pair goes in the host's own `s3.json` (see the override below); the committed `infra/seaweedfs/s3.json` holds the development pair |
| `KEYCLOAK_ADMIN`, `KEYCLOAK_ADMIN_PASSWORD` | random | A temporary bootstrap admin: create a named admin in realm `master`, then delete this one |
| `WEBHOOK_SECRET`, `DEV_JWT_SECRET` | random | `DEV_JWT_SECRET` is unused with `oidc` but must not keep its development value |
| `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ORG_NAME` | the client's owner account | The first sign-in with this e-mail becomes the organization owner |
| `CLOUDFLARE_TUNNEL_TOKEN` | from the tunnel | Only on the host |
| `GEMINI_API_KEY`, Telegram, WhatsApp, SMTP | as needed | Every LLM feature has a fallback; alert channels are optional |

### Overrides on the host

`docker-compose.override.yml` holds what differs from development: Keycloak in production mode, the host's own
secrets files, and `cloudflared`.

```yaml
services:
  keycloak:
    command:
      - start
      - --import-realm
      - --http-enabled=true
      - --http-port=8080
      - --proxy-headers=xforwarded
      - --hostname=https://retail-auth.weaveward.com
      - --hostname-admin=http://localhost:8080
    volumes: !override
      - /srv/cctv-secrets/realm-cctv.prod.json:/opt/keycloak/data/import/realm-cctv.json:ro

  seaweedfs:
    volumes: !override
      - /srv/cctv-secrets/s3.json:/etc/seaweedfs/s3.json:ro
      - s3data:/data

  nats:
    volumes: !override
      - /srv/cctv-secrets/nats.conf:/etc/nats/nats.conf:ro
      - /srv/cctv-secrets/nats-certs:/etc/nats/certs:ro
      - natsdata:/data

  cloudflared:
    image: cloudflare/cloudflared:<pinned release>
    restart: unless-stopped
    command: ["tunnel", "--no-autoupdate", "run"]
    environment:
      TUNNEL_TOKEN: ${CLOUDFLARE_TUNNEL_TOKEN}
    depends_on:
      backend-api: { condition: service_healthy }
```

TLS ends at Cloudflare and travels through the tunnel to `cloudflared`, so Keycloak serves plain HTTP on the
private compose network (`--http-enabled=true`) and trusts the forwarded headers. `--hostname-admin` keeps
the admin console on `http://localhost:8080`, reached through `ssh -L 8080:127.0.0.1:8080 <host>`, because
the tunnel never exposes `/admin`.

### Keycloak realm

The committed `infra/keycloak/realm-cctv.json` is the development realm: localhost redirect URIs and seven demo
users whose password is `demo1234`. Production imports a copy without the users, with SSL required on every
request and the `cctv-web` client pointed at the web origin:

```sh
mkdir -p /srv/cctv-secrets
WEB=https://retail.weaveward.com python3 - <<'EOF'
import json, os
web = os.environ["WEB"]
with open("infra/keycloak/realm-cctv.json", encoding="utf-8") as f:
    realm = json.load(f)
realm.pop("users", None)
realm["sslRequired"] = "all"
for client in realm["clients"]:
    if client["clientId"] == "cctv-web":
        client.update(rootUrl=web, redirectUris=[f"{web}/*"], webOrigins=[web])
        client["attributes"]["post.logout.redirect.uris"] = f"{web}/*"
with open("/srv/cctv-secrets/realm-cctv.prod.json", "w", encoding="utf-8") as f:
    json.dump(realm, f, indent=2)
EOF
```

The import runs only when the realm does not exist yet. For a realm that already exists, set the same values in
the admin console under Clients, `cctv-web`, Settings: Root URL `https://retail.weaveward.com`, Valid redirect
URIs and Valid post logout redirect URIs `https://retail.weaveward.com/*`, Web origins
`https://retail.weaveward.com`. Then create the people who use the system in realm `cctv` (the owner's e-mail
matches `BOOTSTRAP_ADMIN_EMAIL`), require OTP for owners and admins, and consider a password policy longer than
the development `length(8)`.

### Cloudflare Tunnel

Create a tunnel under Zero Trust, Networks, Tunnels, choose the Docker connector, and copy its token into
`CLOUDFLARE_TUNNEL_TOKEN`. Then add the public hostnames in this order, because the first match wins. As a
locally managed `config.yml` the same rules read:

```yaml
ingress:
  - hostname: retail-api.weaveward.com
    path: ^/(api/v1/)?(metrics|readyz)$
    service: http_status:404
  - hostname: retail-api.weaveward.com
    path: ^/api/v1/(docs|openapi\.json)
    service: http_status:404
  - hostname: retail-api.weaveward.com
    service: http://backend-api:8000
  - hostname: retail-auth.weaveward.com
    path: ^/(realms/cctv|resources)/
    service: http://keycloak:8080
  - hostname: retail-auth.weaveward.com
    service: http_status:404
  - service: http_status:404
```

Keycloak's reverse proxy guide exposes `/realms/`, `/resources/` and `/.well-known/` and keeps `/admin/`,
`/metrics` and `/health` internal; the rules above narrow it to realm `cctv`, so the `master` realm and the
admin console stay private. The path rules are a second layer: the API must still refuse to serve metrics to
the internet on its own (go-live checklist in [`../runbook.md`](../runbook.md)).

Cloudflare carries WebSockets through both the Worker and the tunnel, and its 100 MB request limit covers the
50 MB clip uploads from edge boxes. Add a cache rule that bypasses the cache for `retail-api.weaveward.com`, so
no API response or media stream is ever cached, and rate limiting rules for `/api/v1/chat` and sign-in when the
pilot starts.

### Client IP and request ids

Behind the tunnel every request reaches uvicorn from `cloudflared`, so the client address is the
`CF-Connecting-IP` header. The entrypoint still runs uvicorn with `--forwarded-allow-ips "*"`, and the audit log
reads the first `X-Forwarded-For` hop, which a client can forge; both belong to the go-live checklist. Request
ids need nothing extra: the web app sends `X-Request-ID`, the Worker keeps it, and the API logs it and returns
it ([logging.md](logging.md)).

## Web app on Cloudflare Workers

The Worker and its configuration live in `frontend/` (`wrangler.jsonc`, `worker/`). `routes` binds it to the
custom domain `retail.weaveward.com`, which creates the DNS record and certificate on the first deploy, and
`workers_dev` and preview URLs are off, so the app has no second public address.

```sh
npm --prefix frontend ci
npm --prefix frontend exec -- wrangler login       # once per machine; CI uses CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID
make deploy-web-check                              # build and a dry run
make deploy-web                                    # build and deploy
```

The build takes the version from the root `package.json`, or from `APP_VERSION` when the root is outside the
build context (the Docker image), the same order the Python services use, and writes it to `health.json`, which the Worker serves at `/health`. `API_ORIGIN` is a plain variable in
`wrangler.jsonc`; for local testing copy `frontend/.dev.vars.example` to `frontend/.dev.vars`, which git ignores.

The app is private and login-gated, so it must not be indexed: `robots.txt` answers `Disallow: /`, and every
static file, proxied API response and `/health` carries `X-Robots-Tag: noindex, nofollow`. Bot settings for
the zone apply to every hostname in it, so a rule that lets AI crawlers into the public marketing site at
`weaveward.com` must be scoped to that hostname and never to `retail.weaveward.com`.

## Edge boxes and NATS

Edge boxes reach the API at `https://retail-api.weaveward.com` (`EDGE_BACKEND_URL` in
`deploy/edge-box/edge.env.example`). NATS carries ingest, camera commands and live frames, and Cloudflare's
proxy does not carry its raw TCP protocol. Choose one:

| Option | What it takes | What works |
| --- | --- | --- |
| DNS-only `retail-nats.weaveward.com`, TLS on 4222 | A certificate for that name (Let's Encrypt with a DNS-01 challenge through a Cloudflare API token, since the record is not proxied), the `tls` and `authorization` blocks of `infra/nats/nats.conf` with one user per store, a firewall rule for 4222, ideally limited to the stores' addresses | Everything |
| No NATS for edge boxes, `EDGE_TRANSPORT=http` | Nothing extra | Events, metrics and media; no live view and no camera commands (probe, discover, snapshot) from the web app |
| NATS over WebSocket through the tunnel | A `websocket` listener in NATS and a check that the edge agent's client accepts `wss://` URLs | Not verified |

## Migrations

Alembic migrations run when the API container starts (`CCTV_MIGRATE_ON_START=true`). That is safe with one API
container. With more than one, run them once with `docker compose run --rm backend-api cli migrate` and turn the
flag off.

A migration must keep working with the code that is still running: add columns as nullable or with a default,
and drop or rename only in a later release, once nothing reads the old shape. The same holds across processes.
Edge boxes in stores update later than the cloud, so the API keeps accepting the messages and configuration
shapes of older edge agents, and a change in `contracts/` must stay readable by them.

## Versions, releases and rollback

Every change bumps the root `package.json` version, which every component reports:

```sh
curl -s https://retail.weaveward.com/health          # web build
curl -s https://retail.weaveward.com/api/v1/health   # API build, through the Worker and the tunnel
```

`make` exports `APP_VERSION` from `package.json` and compose passes it as a build argument, so the images know
their version without a copy of the repository.

Roll back the web app with `npm --prefix frontend exec -- wrangler rollback`. Roll back the host by checking
out the previous tag and running `docker compose up -d --build`, which is only safe when no migration in
between broke the older code; otherwise it is a restore ([`../runbook.md`](../runbook.md), Backups).

## After a deploy

```sh
curl -sI https://retail.weaveward.com/ | grep -i x-robots-tag              # noindex, nofollow
curl -s  https://retail.weaveward.com/robots.txt                           # Disallow: /
curl -s  https://retail.weaveward.com/api/v1/auth/config                   # issuer https://retail-auth.weaveward.com/realms/cctv
curl -s -o /dev/null -w '%{http_code}\n' https://retail.weaveward.com/api/v1/metrics       # 404
curl -s -o /dev/null -w '%{http_code}\n' https://retail-api.weaveward.com/metrics          # 404
curl -s -o /dev/null -w '%{http_code}\n' https://retail-auth.weaveward.com/admin/          # 404
curl -s  https://retail-auth.weaveward.com/realms/cctv/.well-known/openid-configuration | python3 -m json.tool | head -3
```

Then sign in, open a live view (it exercises the WebSocket path through the Worker and the tunnel), and check
that the API logs show the request ids the browser received.
