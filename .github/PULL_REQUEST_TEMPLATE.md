## Type

<!-- one: new feat | refactor | fix | chore -->

- [ ] New feature / Refactor / Bug fix / Chore

## Summary

<!-- One short paragraph: what this PR does and why. Keep it concise; this is what appears in reports. -->

## Changelog

<!-- Human-readable, one verb-leading bullet per line. No implementation detail. For reporting. -->

- Added ...
- Refactored ...
- Fixed ...

## Migration / Env

<!-- Schema, env vars, or infra changes required. Write "None" if not applicable. -->

- [ ] Database migration (Alembic, `backend/migrations`)
  - [ ] It is additive, or it removes only what the running release no longer reads (see [migrations](../docs/operations/deployment.md#migrations))
- [ ] ClickHouse DDL change (`infra/clickhouse/init`, applied by the API at start)
- [ ] Contract change in `contracts/` that edge boxes already in stores must keep understanding
- [ ] New or renamed env vars (documented in `.env.example` and the component README)
- [ ] Infra / config change (compose, Keycloak realm, NATS, MediaMTX, Cloudflare)
- [ ] None

Notes: ...

## Breaking Changes / Feature Impact

<!-- Behavior that changes for existing users/callers, or a new capability unlocked. Write "None" if not applicable. -->

- None

## Version

<!-- Every PR bumps the root package.json version: patch for fix/chore/docs, minor for feature/refactor, major for breaking. The API, the edge agent and the web app all report it. -->

- [ ] Root `package.json` version bumped: `0.0.0` -> `0.0.0`

## Verification

- [ ] `make check` passes (ruff on the changed Python files, Biome through `npm --prefix frontend run lint`, `npm --prefix frontend run typecheck`)
- [ ] Python tests pass: `make test-contracts test-edge test-backend test-ml` (pytest)
- [ ] Web tests pass: `npm --prefix frontend run test`
- [ ] Web production build passes: `npm --prefix frontend run build`
- [ ] End-to-end passes when `edge/`, `backend/` or `contracts/` changed: `make test-e2e`

## Follow-up

<!-- Anything intentionally out of scope. Write "None" if not applicable. -->
