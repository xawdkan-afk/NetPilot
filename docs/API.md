# NetPilot local API

Run a single Uvicorn worker as the ordinary WSL operator. See the [lab runbook](LAB_RUNBOOK.md) for installation and startup. Interactive Swagger UI is at [localhost docs](http://127.0.0.1:8000/docs) and the machine-readable schema is at [OpenAPI](http://127.0.0.1:8000/openapi.json).

| Method and path | Response |
| --- | --- |
| GET /api/status | Lab handle availability, controller connection, monitoring freshness, storage state, actual route read-back and latest two-path samples |
| GET /api/live | Server-Sent Events. A `status` event on connect and on snapshot changes, plus idle keepalives. Reconnect to get a fresh snapshot. |
| GET /api/operator | Authenticated token check returning `{"authenticated": true}` |
| GET /api/config | Default settings, requested revision, observed controller policy and monitor settings, and whether application was observed |
| PUT /api/config | 202 with the new desired settings revision. Supply the entire `requested` object from GET, including the current revision. |
| POST /api/actions | 202 for a new intent. Send a UUID `id` and a `kind` of `verify-route`, `request-failback` or `simulate`. |
| GET /api/actions/{id} | Current outcome and recorded controller result, or 404 for an unknown UUID |
| GET /api/measurements | Newest inserted observations first. Optional `wan=primary` or `wan=backup`. Each row includes the session, round sequence, UTC observation time and complete sample. |
| GET /api/events | Newest inserted events first. Examples of `kind` filters include `health`, `failover`, `failback`, `routing_error`, `manual_route`, `collection_gap`, `operator_requested` and `operator_result`. |
| GET /api/reports | Per-path sample and health counts, bounds, RTT extrema and means, mean loss, null counts, total events, switches, unsuccessful operator outcomes and collection gap events |

## Reading status and history

A connected lab uses the worker that passed namespace and privilege checks. Without that connection, `present`, `partial` and `absent` describe visible namespace names only. A standalone CLI monitor or controller without `--api` is offline from the API's perspective. On disconnection or staleness, `active_route` becomes null. `last_route`, `observed_at` and `wans` can still describe the last recorded round. Check `stale` before displaying current measurements. A route observation confirms the kernel selection. The separate client and packet capture checks verify service delivery.

Both GET status and SSE expose the observed `policy` and `interval_s` from the connected controller frame, or null without that frame. The requested configuration can differ until applied.

On a fresh retained-route evaluation, `healthy_streak` and `unhealthy_streak` give consecutive counts by WAN. `backup_qualified` means the backup healthy streak met `policy.eligible`. Other routing conditions still apply. `hold_remaining_s` is sampled at evaluation time. These progress fields are null when unavailable, including switch rounds with pre-switch counters. The controller always evaluates a request again on the round that processes it.

SSE publishes status changes as well as measurements. The pair `(session, round)` identifies a measurement round. A freshness change can repeat that pair, and keepalives carry no measurement. Use the oldest WAN completion on the controller's monotonic clock to determine freshness within the connected session. At two probe intervals the round is stale. Public timestamps and history remain UTC. Refresh the installed controller archive with the API so the worker supplies this timing information.

Pass timezone-aware ISO 8601 `start` and `end` timestamps for measurements, events and reports. The range includes the start and excludes the end at millisecond resolution. It defaults to the last 24 hours and spans at most 31 days. For a consistent series of pages reuse the returned start and end, pass `next_cursor` as `cursor`, and stop at null. Page size defaults to 50 with a range of 1–200. Report averages exclude missing values and count their absence explicitly. No observations for a WAN means no aggregate row for that WAN.

## Dashboard history reads

The status response and SSE snapshots include `latest_event_id`, the highest retained event ID, or null for an empty log. Event changes can repeat the same measurement round. Use the ID to refresh event history without polling. Only `failover` and `failback` events with `verified` or `reconciled` outcomes supply switch markers. Plot them at their own `at` timestamps.

By default, measurements use the unchanged raw cursor contract. An optional `bins=1..240` query on GET /api/measurements requests one reduced chart response for the same bounded time window. The optional WAN filter still applies. The page limit does not control this mode and a cursor is rejected. Each equal-duration bin retains up to 12 distinct real rows per WAN, including the first, last, one of each health state, extrema and a missing observation for each metric when present. Rows retain their IDs. The response has no next cursor.

Within that response, matching `mean_rtt_ms_segment`, `loss_percent_segment` or `health_segment` identifiers on a single WAN and session indicate continuity across deliberately omitted records. Identifiers are local to the projection. Null metrics remain null. Use GET /api/reports for the full sample count and mean, or narrow the range for individual measurements.

### Report fields

GET /api/reports adds `event_count` for the selected period. Each populated WAN summary includes `first_at`, `last_at`, `min_rtt_ms`, `max_rtt_ms` and counts named `healthy`, `degraded`, `down` and `unknown`. The existing `samples`, `mean_rtt_ms`, `mean_loss_percent`, `missing_rtt` and `missing_loss` fields retain their meanings. An all-null metric has a null mean and, for RTT, null extrema. See the [reporting rules](ARCHITECTURE.md#phase-5e-reporting) for event counting and export behavior.

## Operator writes

The API generates `operator.token` in its private data directory on first launch. Use the bearer value in Swagger's Authorize dialog. Status, configuration, action results and history are readable on localhost without authentication. Writes require the operator bearer token and a matching Origin when supplied. Keep the token out of URLs and logs.

A configuration update checks its revision and the monitor and controller bounds in the [runbook](LAB_RUNBOOK.md). Read back `applied` before relying on the change. The API can accept settings while disconnected. A connected controller adopts them between rounds, restarts qualification on a settings change, and preserves any longer existing hold-down. CLI overrides on the API-enabled worker only apply until it receives the desired API configuration.

Use a new UUID for each intent. Retrying an existing ID with the same kind and profile returns the original action with HTTP 200. A different payload for that ID, another outstanding action, a settings write during an action or a stale revision returns 409. Invalid bodies and time windows return 422. Authentication, origin and storage or freshness failures return 401, 403 and 503 respectively.

An action progresses from `requested` to `dispatched`. The next observed controller evaluation supplies `confirmed`, `rejected`, `failed` or `uncertain`. A route verification uses the normal kernel read-back. A failback requires the controller's current eligibility checks and verified route outcome. Requests expire after two intervals plus the protocol timeout and ten seconds. An undelivered request expires on session change. A dispatched request with missing acknowledgement becomes uncertain and may reconcile from replayed evidence. Poll the action resource to obtain the final result.

### Simulation and policy status

Status and SSE include `saved_revision`, `applied_revision`, the pending action UUID or null in `pending_action`, and an advisory `failback_block` explanation. Null for the latter permits a request for re-evaluation. Actual approval depends on the next controller decision. The configuration response includes `defaults` with the current revision for staging a reset.

With a fresh simulation-enabled worker, `simulation` supplies an integer `revision` and `profiles.primary` and `profiles.backup` with `delay_ms` and `loss_percent`. Null means unavailable. Send the current status session in the `X-NetPilot-Session` header for all dashboard actions. Simulation requires it. Include the following fields alongside the new UUID in the POST body, substituting the observed profile revision.

```json
{"kind":"simulate","profile":{"wan":"primary","delay_ms":250,"loss_percent":0,"revision":0}}
```

Only this action accepts a profile. Target `primary` or `backup` with whole milliseconds 0–2000 and whole percent 0–100. Target `all` permits only zero for both values. Refresh after session or profile conflicts (409). Unavailable simulation returns 503. Confirmation records the helper's profile read-back. Wait for subsequent measurements to assess the traffic effect. A failed or uncertain operation requires inspection before another attempt.
