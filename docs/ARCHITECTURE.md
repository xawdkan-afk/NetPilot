# Architecture

The [network design](NETWORK_DESIGN.md) specifies both forwarding paths. The client runs inside the lab. The browser and local API stay outside it so an injected outage can be observed throughout the experiment.

| Component | Execution context | Responsibility |
| --- | --- | --- |
| Lab lifecycle and capture | Explicit local operator action using a reviewed, installed helper | Manage exact owned resources, enter verified namespaces, start unprivileged workers and collect bounded evidence. |
| Probe scheduler and policy controller | Ordinary user in np-router | Run parallel bounded probes on both paths, evaluate health, request and verify route selection, publish observations. |
| Route actuator | Narrow privileged operation scoped to np-router | Accept only primary/backup selection for the owned default, verify the resulting route and return actual state or error. |
| API and storage | Ordinary WSL user, loopback HTTP, local SQLite file | Receive controller data over a filesystem Unix socket, serialize database writes, expose validated controls, status, time-range history and reports. |
| Dashboard | Browser, locally served frontend | Subscribe to status via Server-Sent Events and request bounded history via HTTP. Show both paths, sample age, current kernel-confirmed route, failback policy, controls, charts and event history. |

## Measurements and policy

Phase 2 runs a standard-library asyncio observer in np-router. The installed operator helper verifies ownership, enters the recorded namespace while holding the lifecycle lock, and execs the fixed Python archive through setpriv. The observer runs with UID/GID 65534, no new privileges and an empty capability bounding set. The lock is released on exec, allowing manual route selection and impairment during observation. Service-only operations check processes in the affected WAN namespaces. Teardown still checks every owned namespace.

The launcher supplies the two path descriptions from the Phase 1 inventory. Each round verifies the direct kernel route from each specified source to its peer, including destination, interface and absence of a gateway. The existing unreachable covering routes guard against fallback. After a successful lookup, the engine runs source-bound ping, dig and curl concurrently on both paths. DNS verifies the expected A record. HTTP connects directly to that WAN peer and checks status 200 and its identity body. The engine issues only route lookups.

Five echoes are sent 250 ms apart. Counts and mean RTT come from the completed ping summary. Zero replies to five transmitted echoes yields 100% loss and null RTT. Missing counts yield null loss. Protocol timeouts are distinct from local launch, parse and watchdog failures. Each round has one monotonic deadline, by default four seconds, and a five-second start interval. The scheduler skips elapsed ticks and reaps child processes before moving on. Output carries UTC start and completion times and per-check elapsed durations.

| Health | Rule in evaluation order |
| --- | --- |
| Unknown | A supplied sample age exceeds two intervals. Consumers can calculate age from completion time. |
| Down | A source-specific kernel lookup explicitly returns network/host unreachable. Protocols are skipped and their statistics stay unavailable. |
| Unknown | The route lookup fails locally, is malformed or selects an unexpected path, or any required probe has a launch error, invalid output or missing result at the round deadline. |
| Down | All three protocols report a network timeout or verified unreachability. A completed five-echo probe with zero replies provides ICMP evidence. |
| Degraded | Any required protocol fails, the mean RTT is at least 150 ms, or loss is at least 20% under the default thresholds. A refused DNS/HTTP connection is a service failure. |
| Healthy | All protocols succeed and both measured metrics are below threshold. |

## Routing decisions and verification

The Phase 3 controller consumes the Phase 2 stream directly inside the unprivileged np-router worker. Before counting a round it validates identity, timestamps, configuration, probe evidence and classification. Both paths must have current results. The local controller worker records monotonic start and end times for the round and each WAN. It checks order, duration, gaps, oldest observation age and actuator expiry on that clock. UTC labels must parse with a time zone and remain available for historical queries even when the wall clock changes. The oldest path result expires after two configured intervals. Reordered, duplicate, stale or malformed rounds clear qualification. Gaps in numbering or prolonged gaps in time start new streaks.

By default, three consecutive degraded/down rounds on the active path and three healthy rounds on its alternate qualify a failover. Unknown breaks its path’s streaks and inhibits switching on that round. If neither path is healthy, the controller emits an availability reason and retains the route. An optional setting counts only down toward failure. An elective return to primary requires six consecutive healthy primary rounds and elapsed hold-down. Disabling automatic return permits one-shot eligible operator requests. Emergency failover from an unhealthy backup still applies.

Startup reads the kernel route, clears streaks and begins a conservative 30-second hold-down. Both WANs continue to be measured during hold-down. A switch or operator override resets the counters and hold-down. The event stream distinguishes route verification from client connectivity. The independent HTTP witness and packet captures establish service delivery during acceptance.

The installed helper holds an exclusive lock on the owned runtime directory for one controller session. By default its privileged parent accepts only read-back and conditional primary/backup selections on an inherited Unix socketpair. The child enters the verified router namespace and drops privileges before loading monitoring and policy code. The actuator serializes with other lab operations, checks resource identities and configuration, and compares the expected active route and route revision before writing. The revision also detects manual selections between rounds. The actuator rechecks evidence expiry under the lock and uses the Phase 1 route replacement and forwarded-lookup verification.

On a write error the actuator reads the route again under the lock. Observing the requested route yields a reconciled outcome. A confirmed unsuccessful attempt requires fresh streaks and another hold-down before retry. Two unsuccessful attempts inhibit subsequent writes for the episode. Recovery of the active path after failover trouble, loss of the recovered-primary qualification after failback trouble, or an operator override allows requalification. An unknown post-action route or lost actuator channel ends the session with an uncertain event. Control commands carry fixed typed arguments and the web application has no role in this phase.

## Data and controls

The optional `controller --api` mode connects the existing decision worker to a single local API. The installed parent binds `/run/netpilot-api-<operator UID>.sock` with mode 0600 for the invoking operator, records its device and inode for checked cleanup and passes the listener to the unprivileged controller. The worker accepts one connection. Its private actuator socketpair stays inaccessible to the API. The existing lab lease still excludes a second controller.

The API polls this Unix socket, acknowledges committed rounds and sends desired settings and at most one outstanding action. The worker revalidates settings, updates them between rounds and includes the observed revision in its next report. A bounded 128-frame in-memory queue permits replay during API outages. The worker continues independently. Sequence gaps in a session produce explicit events when collection resumes. Unacknowledged data still in memory can be lost if the controller exits. Stale or disconnected data never supplies a current route.

The [HTTP API](API.md) streams current snapshots over SSE. Operator writes require a local bearer token, same-origin browser requests and validated inputs. A single Uvicorn process holds the data directory lock. The API cannot launch privileged processes. Route verification reads the controller's next observation and a requested return uses Phase 3 eligibility checks.

### SQLite schema and retention

Schema version 2 adds a nullable JSON profile column to actions via a migration from version 1. The database uses `PRAGMA user_version`, an atomic initial migration and WAL journaling. Unknown versions fail startup. A shared lock serializes access. Each session/sequence pair in `frames` identifies a committed controller report. The same transaction inserts per-WAN `measurements`, derived `events` and any result for the UUID in `actions`. Replaying an acknowledged or previously committed sequence cannot duplicate its events. Measurements retain nullable probe fields as JSON. Time, WAN and event kind indexes support bounded history. A partial unique index limits pending actions by kind. The writer also checks for any pending action inside the same locked transaction before accepting a new action or settings update. The `settings` table holds immutable configuration revisions.

At startup and hourly the API removes records older than `NETPILOT_RETENTION_DAYS` (1–365, default 30), preserving the latest settings. Deleted pages can be reused by SQLite. Action IDs are deduplicated for the retained history. The API returns HTTP 503 on database errors and reports errors to stream clients. A storage failure withholds acknowledgements.

## Dependencies and installation strategy

| Stage | Requirements | Installation approach |
| --- | --- | --- |
| Lab | Ubuntu 24.04 on WSL 2, iproute2 (ip/tc), iputils-ping, tcpdump, dnsutils (dig), curl, util-linux, Python 3.12 and standalone dnsmasq binary | Check existing tools first. Install only missing Ubuntu packages via an explicit operator package transaction. Use `dnsmasq-base` for local DNS with upstream and hosts-file lookup disabled. Launch a Python standard-library HTTP server in each peer serving only the fixed WAN identity at /health.txt. |
| Monitoring and API | Python venv/pip, FastAPI, Uvicorn, pytest and HTTPX for API tests | Use `python3 -m venv .venv` and its interpreter for installs. Install the pinned runtime and test packages in `backend/requirements.lock`. Use standard-library sqlite3 and subprocess argument lists. |
| Frontend | Node 24.24.0, npm 11.21.3, React, TypeScript, Vite, Vitest, Testing Library with a DOM test environment | Install per-project in frontend. Commit package.json and package-lock.json. Use npm ci for reproducible installs and local package scripts for builds and tests. |

Gate namespace creation, forwarding, qdisc operation, unprivileged ping, DNS/HTTP service binding and capture on actual Phase 1 checks. Prepare package downloads before an offline demo.

## Privilege boundary

Reserve namespace lifecycle, link/qdisc changes, route replacement and capture setup for explicitly invoked, narrowly scoped lab helpers. Install reviewed privileged entry points and their dependencies in administrator-owned paths outside the writable checkout. Use a fixed executable path and argument allowlists, a sanitized environment and a protected manifest. Keep registration, command execution and output paths under helper control. Limit runtime route authority to the verified router namespace and two predefined next hops. Start worker processes inside the target namespace, dropping UID, groups and capabilities before loading project code. ICMP probes use an administrator-installed copy of the packaged ping executable without file capabilities and a namespace-local ping group range for GID 65534.

The web server, dashboard tooling and DNS/HTTP services run as ordinary users. The API receives no sudo grant. The API accepts validated settings, route verification and eligible failback requests. A separate terminal opt-in permits bounded WAN impairments. Lab lifecycle, manual route selection and packet capture remain terminal operations. Record effective IDs and capability checks in the lab evidence.

## Phase 5B live topology

One application-level subscription survives navigation. Each connection takes a four-second bounded status snapshot then opens one same-origin SSE stream. Refresh and teardown abort requests, close the stream and invalidate older callbacks. The client ignores lower rounds and superseded sessions, accepts freshness loss on the same round and allows a new session to restart numbering. It retries at 1, 2, 4, 8 and then 16 seconds. A missing initial event after five seconds or silence on a live sample for two observed intervals plus 600 ms triggers resynchronization. API freshness remains authoritative. No browser wall-clock comparison or regular polling is needed.

The dashboard uses only the confirmed active route. Animation requires a fresh healthy or degraded selected WAN with all three protocols successful. Reduced motion hides moving markers. Animation conveys neither volume nor confirmation of end-to-end client delivery. Device addresses come from the configured topology. Probe results and progress come from the same controller frame. Stale data, disconnection and missing samples clear current metrics. Active failures, backup health eligibility and primary recovery display progress up to each effective threshold. The API and controller retain the full streak counts. The hold-down display rounds up to tenths of a second at the last evaluation. No frontend timers advance policy counters or select a route.

## Phase 5C measurement and event history

The read-only React views reuse the app's single SSE connection. Initial queries share fixed UTC bounds across pages. The browser buffers fresh rounds during history reads and merges by session, sequence and WAN, ordered by measurement time. A session change, reconnect, skipped sequence or backward controller timestamp triggers resynchronization for rolling charts. Old requests are aborted on range changes. Custom windows are fixed. Event history follows database insertion order so a backward UTC adjustment cannot skip records during cursor pagination. Earlier pages keep their original time bounds.

Rolling views use an exclusive upper bound one millisecond after the later of the browser clock and the status observation, at browser millisecond precision. This includes the triggering frame when the browser clock lags WSL. The same rule applies when filtering returned rows. The latest event ID drives event reads. The newest page can render before supplemental marker queries finish. A failed supplement leaves recent records visible and flags incomplete markers.

Overview shares its event feed with the presentation and switch notifications. Elsewhere a change between known routes triggers a bounded lookup for confirmation. Notifications require a verified or reconciled failover or failback in the current session above the previously seen ID and at or below the live status ID. Initial load, session replacement and return from stale or disconnected status establish a new baseline. Notices are temporary and bounded to the four newest pending switches. History remains the durable record.

Adjacent routing decisions can share one summary within a page when their session, reason, route, target, outcome, connectivity, request and WAN states match. Missing IDs, skipped rounds and backward times break a run. Expanding reveals the original rows in descending ID order. Counts and observed spans describe only that displayed run. Grouping has no effect on storage, queries or exports.

Native SVG uses local time labels and marks actual switch timestamps. Nearby labels share a count and list the original times in the label tooltip. Each switch keeps its own marker. It breaks traces on nulls, missing sequences, reversed sequence order or changed sessions. The loss scale is fixed at 0–100%. Colors on the health timeline identify the observed state, including unknown. The plotted span follows the available observations and markers within the chosen window.

The report count selects raw pages through 1,200 measurements and a 180-bin [chart projection](API.md#dashboard-history-reads) for larger windows. A separate read-only SQLite connection scans projected ranges with a query deadline, avoiding the collector's write lock. The client retains at most 6,000 readings, refreshing after 1,200 buffered rows. On reduced charts full-window averages are labeled with the report timestamp. Marker queries retain up to 200 events per switch type and flag truncation. The Events page provides separate 20-record paging. No new runtime dependencies, database migrations, write privileges or controller changes are required.

## Phase 5D operator controls

The dashboard keeps the operator bearer token in memory until lock or page reload. The loopback proxy preserves Host for the API's Origin comparison. The API checks the current controller session and desired profile revision. Only the installed helper can enable simulation, via `controller --api --simulation`. The worker validates the typed request again and sends it over the existing private actuator channel after evaluating the current measurements. The parent checks the opt-in, ownership, deadline and revision under the lifecycle lock. No user-supplied shell command, device or namespace crosses this boundary.

The next frame pairs the earlier probe round with the resulting fault profile. An acknowledged fault change can therefore precede the first affected sample. Route policy remains entirely in the controller. The UI uses the saved settings revision for conflict detection and the observed controller revision for application status.

## Phase 5E reporting

Reports fixes the start and end when a period is applied. Local date inputs use the browser timezone, converted to UTC with an inclusive start and exclusive end. The selected period, generation time and observed bounds are distinct. A dedicated read-only SQLite transaction calculates the full summary from the retained rows and releases its snapshot after the query. The scan has a 15-second deadline and runs outside the collector lock. No storage migration or new write permission is required.

- Each WAN contributes one observation per recorded round. RTT minimum, arithmetic mean and maximum use available round mean RTTs. Loss is the unweighted mean of available round percentages. A measured zero counts. Missing fields remain null, are excluded from their own aggregates and contribute to missing counts. An absent WAN has no summary.
- Health counts include explicit unknown samples. The first and last timestamps describe observed bounds. Collection gaps count logged discontinuities and sum their reported missing rounds. Silence, startup, shutdown and retention can leave additional unobserved time. No uptime, outage duration or recovery duration is estimated.
- All matching event pages contribute to the totals. Only verified or reconciled switch events count as failovers or failbacks. A down entry is a recorded health transition to down. A return is a recorded transition from degraded or down to healthy. These are independent observations and need not form pairs within the period. Operator requests and result records are counted separately, including later reconciliation if present.
- The display highlights the latest eight relevant events in insertion order and charts up to 200 confirmed switch markers. Dense plots use the Phase 5C projection. The report totals use the full summary and event stream. Separate HTTP reads share bounds but have no database-wide snapshot across requests. Refresh after late records, retention changes or a count mismatch.
- CSV downloads use raw cursor pages of 200 in descending insertion order. The browser assembles the file from chunks, so very large exports can require substantial local space. Failure or cancellation prevents a partial download. Columns are allowlisted, strings are quoted, embedded quotes doubled, nulls left empty and formula-like text prefixed with an apostrophe. The browser prints the report alone in a light A4 layout. No credentials, configuration secrets or raw event JSON are included in exports.

### Simulation edits during stale rounds

The API withholds simulation state while observations are stale. The dashboard hides the editor and retains unsent values only within the same session, WAN and fault revision. Fresh status supplies the applied values. Resuming the stream never sends a request. An explicit confirmation still precedes each submission, and the controller checks eligibility independently.

### Phase 6 validation boundaries

The terminal-only `controller --api --test-actuator` option arms a fixed sequence for one registered controller, incompatible with dashboard simulation. The privileged helper consumes steps only after ownership, expected route, revision, configuration and expiry checks. It journals each step with the existing route revision. It first refuses a write before route replacement. On the next qualified selection it performs the normal allowlisted replacement and discards the command acknowledgement before normal read-back. Both errors enter the existing reconciliation path. A confirmed route still requires a successful forwarded lookup. The sequence cannot be armed by an API request, expires with the controller and has no effect on normal launches.

The separate `client-watch --soak` option runs the same fixed, privilege-dropped client for up to 3,600 requests. The ordinary limit remains 900. The foreground validator uses the controller's real stdout trace and read-only SQLite queries alongside independently sampled HTTP and paired captures. It never inserts history or changes policy code. UTC provides labels and the shared monotonic clock provides intervals.
