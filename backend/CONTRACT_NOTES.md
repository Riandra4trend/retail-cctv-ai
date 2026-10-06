# Notes on `contracts/cctv_contracts` (no contract file was changed)

The backend uses the shared package as-is. These are integration notes for the edge team and
suggested (non-blocking) contract improvements.

## How the backend interprets the contracts

1. **Device identity on NATS.** The envelope `device_id` of messages on `cctv.ingest.<store>.<kind>` is
   matched against the registered device's `device_id` (`edge-<token prefix>`, shown in the UI), its
   token prefix, or a previously reported id. When the store has exactly one active device (the normal
   case: one box per store) any `device_id` is accepted and remembered as the device's reported id; with
   several devices an unknown id is dead-lettered. **Recommendation:** edges send their token prefix (the
   8 characters after `cctv_edge_`) or the UI `device_id` as `device_id`.
2. **Subject vs payload.** The store in the subject must equal `store_id` and the kind in the subject
   must equal `kind`; otherwise the message is dead-lettered (`ingest_failures`) and acked.
3. **`IngestBatch` over HTTP** is validated item by item (the Pydantic model would reject the whole batch
   for one bad item); the request shape is unchanged.
4. **Ephemeral kinds.** `live_state` received over HTTP is kept in memory and republished on
   `cctv.state.<store>.live_state` so every API replica sees it; `positions` over HTTP are republished on
   `cctv.state.<store>.positions`. Over NATS the backend subscribes to `cctv.state.>` (core NATS).
5. **Media.** The cloud shows `ready` only after `POST /api/v1/edge/events/{event_id}/media` stored the
   file; the edge can upload before or after the event message (the event is upserted from the embedded
   `EventMessage`). Upload failures answer `failed`, so the outbox should retry.
6. **Commands.** All commands use request/reply on `cctv.cmd.<store_id>` with timeouts (8 s default,
   discovery = payload timeout + 5 s). `config_changed` and `live_stop` are sent as requests with a 2 s
   timeout and the reply is ignored, so edges should reply (any `CommandReply`) but need not. `live_start`
   is renewed every 10 s with `ttl_seconds` 20.
7. **Live frames.** Body = JPEG, header `Cctv-Live-Meta` = `LiveFrameMeta` JSON; frames without the header
   are ignored. A `live_start` reply with `ok=false` whose `error` contains "offline", "no frame" or
   "not running" is shown to viewers as `camera_offline`, other errors as `error`.
8. **Health.** A `HealthMessage` older than the last applied one (by `sent_at`) does not overwrite device or
   camera state; camera `status` is forced to `disabled` for cameras disabled in the cloud.

## Suggested contract improvements (non-blocking)

* `CommandReply` could carry a machine-readable `code` (e.g. `camera_offline`, `unknown_camera`) instead of
  free-text `error`, so the live-view status mapping does not depend on wording.
* An explicit `device_id` in `EdgeConfig` (echoing the authenticated device) would let edges learn the id
  the cloud expects without extra configuration.
