# Validation record

## Phase tracker

| Phase | Status | Evidence or next gate |
| --- | --- | --- |
| 0 — Initialization and planning | Complete | Project structure, design, test plan and tool inventory established. |
| 1 — Isolated virtual dual-WAN network | Passed | Both forwarding paths, rollback and cleanup verified. |
| 2 — Monitoring and health | Passed | Independent measurements, protocol failures and recovery verified. |
| 3 — Routing policy | Passed | Automatic and requested return, anti-flapping and forwarding verified. |
| 4 — API and storage | Passed | [Live acceptance](#phase-4-live-acceptance) included restart and history checks. |
| 5 — Dashboard | Passed | [Final verification](#phase-5e-final-verification) included controls, exports and browser checks. |
| 6 — Reliability | Passed | [Live verification](#phase-6-live-verification) included a 30-minute baseline. |
| 7 — Demonstration and final delivery | In progress | [Phase 7A complete](#phase-7a-final-verification). [Phase 7B kit](#phase-7b-portable-installation-and-reproduction-preparation) prepared for review. Fresh installation, independent reproduction and final deliverables pending. |

The following results summarize separate WSL 2 trials on Ubuntu 24.04. The [installation guide](INSTALL.md) lists the reference tools. The [test plan](TEST_PLAN.md) describes the procedures and where fixture data is used. Raw evidence, local paths, machine inventories and individual records stay outside the distribution.

## Phase 1 lab verification

| Live gate | Observation |
| --- | --- |
| Client forwarding | Primary and backup each returned two of two ICMP replies, the expected DNS A record and HTTP 200 with the selected WAN’s body. Simultaneous captures counted 13 client HTTP packets on the selected path and zero on the other in each trial. |
| Independent probes | Both WAN-specific addresses passed ICMP, DNS and HTTP checks with primary selected and again with backup selected. |
| Delay and random loss | Primary mean RTT rose from 0.170 ms to 250.236 ms under 250 ms added delay. At 50% configured loss, 18 of 30 echoes returned. |
| Outage and reset | Both client and primary probes received zero of 30 replies under 100% primary loss. The backup responded and served the client after manual selection. Reset restored the primary HTTP body and cleared both fault profiles. |
| Isolation and lifecycle | Collision refusal, rollback, two setups, two starts, two stops and two cleanups passed. The driver matched before/after IPv4 and IPv6 routes, interface attributes and namespace handles and confirmed absence of the runtime directory. |

## Phase 2 monitoring verification

The live monitoring trial used a two-second interval.

| Gate | Recorded evidence |
| --- | --- |
| Baseline and scheduling | Both WANs were healthy for 12 consecutive rounds. Each returned 60 of 60 echoes, the expected DNS answer and its own HTTP 200 response. All 25 recorded rounds across the baseline and fault sessions had valid source-specific routes and transitions. Rounds did not overlap within either session. The longest took 3.057 seconds against a 4-second deadline. |
| Path independence | Adding 250 ms to the standby yielded a mean RTT of 250.499 ms on backup with primary selected, and 250.496 ms on primary with backup selected. Only the impaired WAN degraded. |
| Loss, outage and recovery | At 50% configured random loss, primary lost four of five echoes in the qualifying round. During the full outage it received zero of five, reported null RTT and timed out on DNS and HTTP. Backup stayed healthy. Primary transitioned from down to healthy after restoration. |
| Service failures | Stopping primary DNS produced `dns.refused` with HTTP working. Stopping primary HTTP produced `http.connect_failed` with DNS working. Restarting each service restored healthy status. |
| Privileges and forwarding | Every round reported EUID 65534. The launcher and monitor startup checks enforced the owned router namespace, zero effective and bounding capabilities and no new privileges. Client requests used backup after observation and primary after the explicit operator reset. |
| Cleanup | Both cleanup calls reported absent. The driver matched before/after host IPv4 and IPv6 routes, interface inventory and namespace handles. Post-run inspection also found all four lab handles and the runtime directory absent. |

## Phase 3 automatic routing

| Live transition | Kernel route verified | First successful post-verification client request completed | Failed client requests |
| --- | ---: | ---: | ---: |
| Default primary outage → backup | 16.961 s | 17.775 s | 17 |
| Default primary restoration → automatic return | 32.007 s | 32.865 s | 0 |
| Accelerated sustained primary degradation → backup | 5.365 s | 5.468 s | 0 |
| Eligible operator request → primary | 1.877 s | 2.213 s | 0 |

Times start at the corresponding fault, restore or request command acknowledgement. The default session used 5-second rounds, a 2-second protocol timeout, 3 unhealthy active rounds, 3 healthy alternate rounds, 6 healthy primary recovery rounds and a 30-second hold-down. On the sixth recovered primary round, 2.118 seconds of hold-down remained. Automatic return occurred on the next round. The second session used 2-second rounds, a 1-second timeout, an 8-second hold-down and disabled automatic failback.

Across the run, 188 independent client HTTP requests sampled connectivity at approximately one-second intervals. During the primary outage the gap between successful responses enclosing the failures was 18.006 seconds. Each of the four routing actions had a matching forwarded lookup and an independent HTTP 200 response with the expected WAN identity. All six paired capture checks recorded client HTTP packets on the selected interface and zero on the alternate.

Two brief two-round degradation episodes and a short partial-loss episode produced zero switches. The dual outage kept the current route and emitted `neither_path_healthy`. With automatic return disabled the early request was refused, 12 healthy primary rounds elapsed on backup, and a fresh request returned traffic to primary. External manual selection produced a resynchronization event. A competing controller was refused. Both controller sessions ran their decision workers as EUID 65534 and stopped through the scoped stop command.

## Phase 4 live acceptance

SSE delivery checks correlate consecutive samples by session and round. Requested failback waits for actual qualification. A wall-clock step could previously reset healthy streaks. The controller uses monotonic timing for freshness, ordering and deadlines, with UTC labels for history. The [decision record](DECISIONS.md) describes the correction.

| Check | Verified evidence |
| --- | --- |
| Controller and SSE | One session, worker EUID 65534, competing launch refused. SSE delivered rounds 2 and 3. Route verification was confirmed. The driver checked unauthorized writes, invalid settings, revision preservation and duplicate action requests. |
| Timing and counters | From round 2 the applied revision used 2 s intervals, 1 s timeout, 3 failure and 3 alternate qualification rounds, 6 recovery rounds, 8 s hold-down and disabled automatic return. Round 12 showed 11 healthy observations on each WAN. All 22 decisions had increasing monotonic completion times and positive remaining freshness. Measured and validated states agreed. No invalid rounds or unexplained resets occurred. |
| Failover | Primary went down at round 13. Round 15 verified `active_unhealthy` through 10.77.2.2 on r-w2. Capture counted 12 client HTTP packets on backup and zero on primary. |
| Requested return | Round 21 reached six healthy primary observations and zero remaining hold-down. Round 22 verified `requested_failback` through 10.77.1.2 on r-w1. Capture counted 12 packets on primary and zero on backup. Both client checks returned the expected HTTP 200 identity, DNS address and two echo replies. |
| Persistence | The same fixed 24-hour UTC range returned identical reports before and after restarting Uvicorn. Each WAN had 22 samples. Three unavailable primary RTT values remained null. Both switches persisted with zero failed actions and zero collection gaps. The driver also verified health history, pagination, saved settings, the confirmed action and the failover reason. |
| Shutdown | The stopped controller showed stale data and no current route. Cleanup returned absent twice and host routes, links and namespace identities matched baseline. Post-run inspection found no owned namespace handles, runtime directory or operator socket. |

## Phase 5 dashboard

- Browser checks covered both themes, responsive navigation, device details, keyboard operation, reconnects and unavailable data. In a live requested-return scenario the outage was visible in round 13, backup selection in round 15 and primary return in round 22. The interface caps progress indicators at qualification without changing the counters.
- Historical charts preserved three missing primary RTTs during an outage and showed the measured 250.255 ms standby peak. Reports retained 28 samples per WAN and two switches across restart.
- The controls trial recorded ten confirmed actions, 25 samples per WAN, two verified switches and zero collection gaps. Test fixtures used separate databases.

## Phase 5E reports and presentation

A restore interaction originally timed out during a stale observation. The browser now retains drafts only within the same WAN, controller session and fault revision. The test distinguishes submission from outcome. A concurrent cleanup refusal was consistent with delayed veth peer removal. The original transient interface was no longer present at inspection. Bounded verification and identity checks remain in place. Recovery ended with absent lab state and the original host inventory.

### Phase 5E final verification

**Live forwarding.** The 250 ms preset produced 250.262 ms RTT at round 5. Round 9 measured 20% loss with 40% configured. The outage began at round 13. After three down rounds the kernel verified backup at round 15. The restore click at round 16 sent exactly one revision 5 primary reset, received HTTP 202 and reached confirmed. Primary was healthy again at round 18 and eligible at 23. Requested failback was verified at 24 with seven healthy rounds and no remaining hold. All ten unique operator requests were confirmed. Both profiles were clear at revision 9 and the next probe showed two healthy WANs.

| Switch | Kernel path | Primary packets | Backup packets | Client checks |
| --- | --- | ---: | ---: | --- |
| Automatic failover | `r-w2` via 10.77.2.2 | 0 | 13 | ICMP 2/2, DNS 192.0.2.80, HTTP 200 backup |
| Requested failback | `r-w1` via 10.77.1.2 | 12 | 0 | ICMP 2/2, DNS 192.0.2.80, HTTP 200 primary |

The PDF and CSVs covered the same 52 measurements and 33 events. The later live query contained one additional round per WAN. Check exports against their own fixed window and generation time. Both themes, desktop and mobile views, expanded presentation, chart markers and failed-link styling were reviewed.

| WAN | Healthy / degraded / down / unknown | RTT min / mean / max (ms) | Mean loss | Missing RTT / loss |
| --- | --- | --- | ---: | --- |
| Primary | 17 / 4 / 5 / 0 | 0.030 / 23.868 / 250.262 | 21.538% | 5 / 0 |
| Backup | 26 / 0 / 0 / 0 | 0.027 / 1.979 / 50.263 | 0% | 0 / 0 |

## Phase 6 reliability and system validation

The [validation matrix](TEST_PLAN.md#phase-6-reliability-validation) covers repeated faults, simultaneous loss, controller restart and a controlled actuator refusal. Local checks passed 81 Python tests with 26 subtests, 27 frontend tests, lint and the production build.

### Phase 6 live verification

The [reliability results](PHASE6_RESULTS.md) include distributions, HTTP outcomes, switch reconciliation and sampling limitations.

- Independently recomputed the timings, client failure bursts and statistics from JSONL records and queried SQLite in immutable read-only mode. Integrity check passed. Both controller sessions matched 507 frames including startup, 1,010 measurements and 53 events. All 30 paired captures matched the log. All successful witness responses identified the expected route. The single replayed request produced one confirmed action.
- Six standard failovers averaged 15.828 s. All met the 20 s limit. Three ordinary automatic returns averaged 31.933 s. The separate trial deliberately refused one write and reconciled its retry. The one degraded observation during injection had no RTT and 100% ICMP loss. No unplanned switch or client failure occurred.
- All 361 baseline rounds were healthy across 1,800.000246 monotonic seconds. All 1,799 baseline requests succeeded. The planned restart separated sessions by 4.865 s. No intra-session collection gaps were logged.
- Both cleanup calls returned absent and host inventory matched. The delayed-peer regression remained covered by the prior successful suite. A subsequent read-only WSL check found no remaining named namespaces, runtime files, operator socket or visible NetPilot service processes. The installed helper matched source.

## Phase 7A installation and demonstration preparation

**Preparation began on 22 December 2026.** Added [Windows and WSL installation](INSTALL.md), the [demo sequence and component guide](DEMO.md), [independent checklist](REPRODUCTION.md) and a fresh-install script. The foreground launcher serves the built dashboard and API on loopback, uses the installed helper for the lab and checks the controller session and fresh simulation data. It keeps the demo's database and token separate in private `var/demo/`, with controller traces and successful capture summaries per run. The installed helper, monitoring and routing implementations, defaults, database schema and authentication are unchanged.

**Readiness review.** Traced five navigation routes, device details, simulation presets, eligibility checks, policy revisions, time filters, exports and shutdown against the API and operator code. No unfinished dashboard routes, inert navigation targets or functional placeholder screens found. The operator-token input hint is intentional. The installed standalone `monitor.pyz` contains an older `monitoring/cli.py`. The demo uses the independently checked current controller bundle. No installed file was replaced. The site requires a local build and a single operator. Browser actions can queue for a round. Captures are bounded client checks. Charts and sample counts cannot establish continuous service.

**Local checks with the lab stopped**

- `./netpilot check` passed on the WSL installation with the standalone warning. The helper, ping and controller matched. `./netpilot package` produced two valid archives in a temporary directory. Shell syntax checks passed on both scripts. `.venv/bin/python -m pip check` found no broken requirements.
- `.venv/bin/python -m pytest -q tests --tb=short` passed 89 tests and 26 subtests with the existing Starlette test-client deprecation warning. After adding console coverage, `.venv/bin/python -m pytest -q tests/test_phase7a.py --tb=short` passed all 9 focused tests. Coverage includes rejected input, failed capture, successful capture and stop. These lifecycle tests use doubles.
- In `frontend/`, `npm run lint`, `npm test` (27 passed) and `npm run build` including TypeScript passed. `.venv/bin/python -m tests.phase7a_browser` passed against the real loopback API and production build with an empty temporary database. Chromium exercised desktop dark and mobile light navigation, token unlock and lock, SSE, expanded topology, empty history and report availability. The API showed offline controller, absent lab and no active route. Both servers exited.
- A pseudo-terminal check with a temporary listener on 5173 refused startup before data directory creation or lab setup. The stopped status command reported API offline. Host link and route fingerprints matched across that check. Read-only WSL inventory found no named namespaces, lab runtime directory, operator socket or listeners on either demo port. All eight accepted Phase 6 input hashes matched the private manifest. The soak was not repeated.
- All 109 local Markdown links and anchors resolved across 14 documents. The new Bash examples passed syntax checks. Whitespace, `git diff --check` and ignore checks for demo credentials, SQLite and run logs passed.

### Phase 7A dashboard verification

**Operator-reported rehearsal before the dashboard changes.** Startup, monitoring, simulation, automatic failover, failback, dual-WAN recovery, policy customization, reports, exports, presentation and safe shutdown worked. This was one operator’s rehearsal.

**Reproduction and correction.** In an isolated Chromium replay of retained observations, a browser clock one second behind WSL excluded a confirmed switch from the end-exclusive history request. SSE updated the topology, but the next round carried the same latest event ID. Recent events stayed behind until reload. This demonstrates a failure mode. The original rehearsal did not establish the clock offset. Rolling query and display windows now include the triggering observation. The same replay showed one matching switch on arrival and on the next round with one stream and no refresh.

**Local checks after changes**

- In `frontend/`, `npm test` passed 33 tests. `npm run lint` and `npm run build` passed, including TypeScript. Tests cover clock skew, failed supplementary reads, grouping boundaries, confirmed notices, deduplication, expiry, chart positions and keyboard inspection.
- `.venv/bin/python -m pytest -q tests --tb=short` passed 90 tests and 26 subtests with the existing Starlette warning. `.venv/bin/python -m tests.phase7a_browser` checked the production build against an empty temporary API, including keyboard focus, offline status, both themes, navigation, lock and unlock. Both servers exited.
- The isolated replay used an immutable source database and a disposable copy with controlled status frames. Chromium checked presentation from 320 to 1440 px, live, stale and offline labels, reduced motion, both switch banners, grouped technical records and marker spacing. Both CSVs matched the same bounded database window in descending ID order. The decoded two-page A4 PDF matched state counts, RTT, loss, missing values, requests and switches. No browser URL appeared. No live faults or soak were repeated.
- The private distribution manifest was refreshed separately from the previous audit. Prior evidence hashes, local documentation links, ignore rules and `git diff --check` were checked.

### Phase 7A final verification

**Complete on 25 December 2026.** The operator approved the updated dashboard and confirmed successful [live verification](DEMO.md#short-verification-after-dashboard-changes) on the installed system. The retained records support the following independent checks.

- SQLite passed `PRAGMA integrity_check` in immutable read-only mode. The latest startup and 76 consecutive rounds matched the controller trace. All 152 WAN observations were healthy, with successful ICMP, DNS and HTTP checks and zero measured packet loss. Primary remained selected. This session contains no switch or client capture.
- Across five demonstrations, 2,525 controller frames matched the stored frame events and 5,040 WAN observations matched their recorded states. Six failovers and four failbacks matched the event records. Five earlier client checks covered both WANs. Each received two echo replies, the expected DNS answer and HTTP 200 with the selected WAN identity. Each capture recorded matching packets on the selected interface only. These checks sample forwarding at capture time.
- A read-only WSL inspection found no NetPilot namespace handles, lab interfaces, helper runtime state, API sockets, matching processes or listeners on the two demo ports. The host link and IPv4/IPv6 route fingerprint was stable across that inspection. Successful launcher shutdown requires the helper to match the setup fingerprint. The latest run retained no separate before/after fingerprints, so the historical comparison relies on the operator-confirmed shutdown.
- `./netpilot check` passed directly in WSL with the known optional standalone monitor warning. The sandbox could not inspect WSL netlink or validate installation ownership. No privileged lab operations were repeated. The approved application and test files matched the previous private checksum manifest, so the successful regression and browser checks above were reused. The final source review checked file names, personal identifiers, secrets, ignore rules, document links and staged whitespace.

**Pending for Phase 7.** Verify a fresh installation and obtain [independent reproduction](REPRODUCTION.md) by another group member. The [remaining milestones](MASTER_PLAN.md#remaining-phase-7-work) include the evidence index, report and group demonstration. Keep sign-off, raw evidence and individual contributions private.

## Phase 7B portable installation and reproduction preparation

**Prepared for review.** The [guide](INSTALL.md) uses a verified source archive instead of a Git clone. The [independent worksheet](REPRODUCTION.md) separates a fresh installation from a second operator’s observations. It records the package hash and requires inventories before startup and after shutdown.

**Automated checks on the existing WSL system**

- Reviewed the 104 source files against the approved Phase 7A snapshot. Only documentation changed. The source package uses neutral ownership metadata, retains all five executable modes and includes an internal SHA-256 list. Separate checksums cover the archive and loose installation guide. Distribution files and private validation records stay outside Git.
- Used the documented extraction block in a temporary Linux home. A second extraction refused the existing target. Created a fresh virtual environment and installed all 22 locked Python packages from local wheel cache data. `pip check` and imports passed. `npm ci` installed into an empty frontend using an isolated copy of the npm cache. No previous project dependency directory was used.
- `./netpilot package` produced both worker archives in temporary storage. Their source modules matched. `./netpilot check` read the existing WSL installation and reported the known optional standalone monitor warning. `.venv/bin/python -m pytest -q tests --tb=short` passed 90 tests and 26 subtests with the existing Starlette warning. Frontend lint, all 33 tests and the TypeScript/Vite build passed.
- `.venv/bin/python -m tests.phase7a_browser` used the installed Chromium executable with the extracted production frontend and API, an empty temporary database and no lab. Both servers exited. WSL link and route fingerprints, named namespaces and the four installed files matched before and after. Existing demo evidence hashes matched. The worksheet’s read-only inventory function returned identical results twice.

**Pending.** No new Windows or Ubuntu environment was provisioned. Online dependency retrieval, privileged installation, real namespace startup, the live fault sequence and the second operator’s sign-off require the [manual checks](TEST_PLAN.md#phase-7b-portable-kit). No new network acceptance or soak result is claimed.

## Distribution review

The working documents omit individual details, local machine paths and private sign-offs. Raw evidence and the original records remain private. The development history contains personal data. Keep it private and use only a newly reviewed source snapshot for distribution.

Local validation covered file contents and metadata, Git objects and ignore rules. `.venv/bin/python -m pytest -q tests --tb=short` passed 90 tests and 26 subtests with one existing Starlette deprecation warning. In `frontend/`, `npm test` passed all 27 tests. Lint and `tsc --noEmit` passed. No live lab operation or soak was repeated.

## GitHub distribution

The publication snapshot uses the reviewed 7B source kit. The archive SHA-256 matches `84a2c105c7e5a6d7231b829fce8066dc9a3365ff9cd7508081e1ec33e96cfb23` and all 104 internal file checks passed. The original overview is in [PROJECT.md](../PROJECT.md). Git checkouts use a commit ID for reproduction. The archive manifest applies only to the original kit.

In an isolated Linux workspace, `npm run lint`, `npm test` (33 tests) and `npm run build` passed after a clean dependency install. With the locked Python dependencies, `python -m pytest -q tests` produced 87 passes, 26 passing subtests, two failures and one skip. The workspace lacked the ping and dnsmasq binaries and denied creation of Unix domain sockets. The GitHub workflow includes the required utilities and runs the full suite. No live fault injection or independent WSL installation took place in this check.

## Clock test isolation

The clock boundary test failed on GitHub Actions at a988035. The API test client runs a collector against a missing socket. Its disconnect handler can clear the simulated session before the assertion. Adding a temporary 600 ms delay before status reads reproduced the failure. The test now owns a separate service and temporary database without starting the collector. The original route and freshness assertions remain in place. The delayed check and 100 consecutive normal runs passed locally.

Local Python checks passed 87 tests and 26 subtests. The workspace lacked dnsmasq (one skip) and ping, and denied Unix socket creation. The last two checks were deselected locally. GitHub Actions retains the full test suite.
