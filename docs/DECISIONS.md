# Architectural decisions

Design decisions through Phase 4. Runtime verification is assigned to the phase gates.

| Decision | Reason and consequence |
| --- | --- |
| Use four isolated IPv4 namespaces and three veth pairs. Co-locate test services with each WAN gateway. | Each provider can fail independently on one machine. Duplicate service loopbacks provide one client destination while keeping return routing static. The experiment measures a virtual path, with shared WSL CPU and kernel. |
| Probe each WAN gateway address from the lab router. Use a shared service IP only for client verification. | The connected routes allow concurrent standby and recovery measurements. Seeing a healthy gateway alone cannot prove client forwarding, so the gates require end-to-end requests and captures. |
| Change a single default route inside np-router. Keep health qualification and route actuation separate. | The kernel determines the actual path. The controller can reconcile after failure, and pure policy tests can exercise timing boundaries. |
| Use asymmetric qualification and a hold-down with configurable failback. | A sustained fault can cause a switch sooner than a recovering primary can reclaim traffic. This trades a bounded recovery delay for fewer reversals. |
| Keep the browser and API on loopback and separate privilege from the application. | The dashboard remains reachable during faults. A narrow local actuator handles the two permitted route choices without granting the web process network administration rights. |
| Use SQLite, one writer and Server-Sent Events. | One local operator and two WANs fit the storage and refresh needs. Transactions and unique event IDs support restart and retry verification without an external database or broker. |
| Verify networking in stages and preserve provenance. | Reported WSL checks inform feasibility. Lab-specific forwarding, impairment, timing and privileges require independent evidence before delivery. |

## Phase 1 implementation

The operator installs a single isolated-Python entry point in an administrator-owned directory. The directory provides a stable lock across setup and final cleanup. A separate mode-0700 runtime directory holds the atomic manifest and service log. The HTTP fixture responds to one path in memory, which avoids exposing a filesystem directory. The unprivileged test suite uses Python unittest discovery and is compatible with pytest.

## Phase 3 implementation

A private inherited Unix socketpair connects one unprivileged controller to its scoped actuator. This permits long-running control without renewable sudo credentials or a privileged application process. Route revisions and kernel read-back protect the interval between observing and selecting a route. A successful forwarding lookup and a successful new client HTTP request are recorded as separate observations.

## Phase 4 implementation

Server-Sent Events replace the planned browser polling. A one-way stream supports reconnects and fresh snapshots while ordinary HTTP requests carry authenticated writes. SQLite retains history across server restarts. The controller's bounded queue and session/sequence acknowledgements isolate probing from storage delays. Pending requests expire or become uncertain on lost contact. The API never retries a dispatched command blindly.

### Clock choice and acceptance evidence

A WSL wall-clock step interrupted recovery streaks in a controlled reproduction. The controller and API now use the worker's monotonic timestamps within a connected session for elapsed time and expiry. UTC remains the history clock. A query ending at the current UTC instant can temporarily omit a record written before a backward step. The acceptance driver therefore reuses a fixed 24-hour range centered on test startup and reconciles both counts to the final round. The [live run](PROGRESS.md#phase-4-live-acceptance) verified both changes across 22 rounds and an API restart.

## Phase 5D

Use an explicit per-controller simulation opt-in and the existing private actuator socket. This keeps ordinary API sessions free of fault privileges and avoids a second privileged daemon. Whole-number profiles, revision checks and one outstanding action make retries and stale tabs distinguishable. A fault reset never forces a route change, so the normal recovery rules still govern return traffic.
