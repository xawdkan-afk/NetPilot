# NetPilot WSL operator runbook

Run these commands in Ubuntu from `~/projects/NetPilot` as your ordinary user. Use a dedicated lab session. The operator helper accepts fixed lab operations. It serializes them on its root-owned installation directory. Run the test driver under the ordinary operator account.

For the complete classroom workflow, use the [installation guide](INSTALL.md) and [demo runbook](DEMO.md). The commands below are separate low-level operations and historical acceptance procedures. Do not run them alongside the launcher or rerun acceptance scripts over existing evidence.

## Install the reviewed helper

The Phase 1 dependency set is Python 3.12, iproute2, util-linux, procps, coreutils, iputils-ping, tcpdump, curl, dig and dnsmasq-base. The last package supplies the stand-alone DNS responder. Check first.

```bash
dpkg-query -W -f='${Status} ${Version}\n' dnsmasq-base
```

If missing, run `sudo apt-get install --no-install-recommends dnsmasq-base`. For the first helper installation, review [the operator CLI](../lab/netpilot_lab.py), then run the following. If the destination already exists, inspect its ownership and contents before replacing a previous NetPilot version. Update the installed copy after reviewing changes, with the lab stopped and cleaned up.

```bash
sudo install -D -o root -g root -m 0755 lab/netpilot_lab.py /usr/local/lib/netpilot/netpilot-lab
sudo install -o root -g root -m 0755 /usr/bin/ping /usr/local/lib/netpilot/ping
cmp lab/netpilot_lab.py /usr/local/lib/netpilot/netpilot-lab
lab=/usr/local/lib/netpilot/netpilot-lab
```

Install the ping copy again after updating iputils-ping. The helper checks its contents against the packaged executable and requires a root-owned mode-0755 copy with no file capabilities. Probes use the client or router namespace’s ping group range with an empty capability bounding set.

The installed script uses isolated Python. Its ancestors must be root-owned and protected from writes by group and other users. Commands use ordinary interactive sudo. Keep elevated execution limited to the installed helper and the documented disposable collision fixture in the acceptance test.

## Start and exercise the lab

```bash
sudo "$lab" setup
sudo "$lab" start
sudo "$lab" status
sudo "$lab" check client
sudo "$lab" check primary
sudo "$lab" check backup
sudo "$lab" capture
sudo "$lab" select backup
sudo "$lab" capture
```

Setup creates the [four namespaces and three links](NETWORK_DESIGN.md). Start launches DNS and HTTP on both WANs as UID/GID 65534 with zero effective capabilities. The client uses the shared address 192.0.2.80. Router probes query each peer directly. Each `check` sends real echoes, validates a DNS A answer on port 1053 and checks the WAN-specific HTTP 200 response on port 8080. `capture` opens both router WAN interfaces, exercises the client, decodes bounded captures and prints packet counts and timestamped examples in JSON. Only client HTTP flows are included in that filter.

## Inject and clear faults

```bash
sudo "$lab" impair primary --delay-ms 250
sudo "$lab" sample primary
sudo "$lab" impair primary --loss-percent 50
sudo "$lab" sample primary
sudo "$lab" outage primary
sudo "$lab" sample primary
sudo "$lab" restore primary
sudo "$lab" stop-service backup dns
sudo "$lab" start
sudo "$lab" reset
```

Each profile replaces the previous NetPilot profile on that WAN. Delay accepts integer milliseconds from 0 to 2000. Loss accepts a percentage from 0 to 100. An outage applies 100% loss to WAN replies. `sample` reports 30 ICMP transmissions, the received count and measured mean RTT. `restore` clears one WAN impairment. `reset` clears both and selects primary. `start` repairs missing service workers on a reachable lab.

## Stop and clean up

```bash
sudo "$lab" stop
sudo "$lab" cleanup
sudo "$lab" status
```

Stop leaves the topology available for service restart. Cleanup also stops recorded workers if needed, then removes the owned namespaces, their veth pairs and the runtime directory. An absent lab reports `{"phase": "absent"}`. The administrator-installed helper remains available for future runs.

A conflicting namespace, changed resource identity, unknown process or unexpected interface prevents deletion. On failure, retain the error and inspect `sudo "$lab" status` and, if present, `sudo cat /run/netpilot-lab/state.json` and `sudo cat /run/netpilot-lab/services.log`. Retry cleanup after resolving the reported conflict. An interrupted operation with ambiguous ownership requires operator inspection of that specific object.

## Reproduce the acceptance tests

```bash
python3 -m unittest discover -s tests -p 'test_phase1.py' -v
mkdir -p var
set -o pipefail
python3 tests/phase1_live.py 2>&1 | tee var/phase1-live.log
```

Start the live driver with the lab absent. It verifies that the installed helper matches the checkout, snapshots the host, creates a disposable exact-name collision and checks that setup and cleanup refuse it. The driver removes only the fixture it created. It then injects a setup interruption after veth creation to exercise rollback, runs setup and start twice, checks the topology and worker identities, switches both ways, and requires matching captures. The fault checks measure added delay, partial loss and complete loss with a healthy alternate. The final checks run stop and cleanup twice, compare both host routing families, link attributes and named namespace identities, and require the runtime directory to be absent.

The last line begins with `PASS live acceptance` only after all assertions pass. Save the log for Phase 1 review. A failing run includes the last completed operation. Evidence recorded for this checkout is in the [progress log](PROGRESS.md).

## Phase 2 monitoring and acceptance

From an ordinary WSL terminal in the repository root, start with the Phase 1 lab absent. This single operator command builds the standard-library Python archive, installs it and the updated helper beside the verified Phase 1 ping copy, runs the live scenarios and cleans up. It uses the existing sudo configuration. The new run writes `var/phase2-live.log`.

```bash
bash tests/run_phase2_live.sh
```

For an observation session after installation, run the following commands. The short example prints two-WAN JSON Lines for 12 rounds. Omit `--rounds` for continuous observation. Ctrl-C or SIGTERM stops the observer and reaps active probes.

```bash
lab=/usr/local/lib/netpilot/netpilot-lab
sudo "$lab" setup
sudo "$lab" start
sudo "$lab" monitor --rounds 12
sudo "$lab" cleanup
```

| Option | Default | Meaning |
| --- | --- | --- |
| `--interval` | 5 seconds | Scheduled start-to-start interval, 0.25–3600 seconds. Missed ticks are skipped. |
| `--timeout` | 2 seconds | Integer protocol timeout, 1–60 seconds. All probes in a round share an additional outer deadline of timeout plus 2 seconds. |
| `--latency-ms` | 150 | Positive mean ICMP RTT threshold. Equality triggers degradation. |
| `--loss-percent` | 20 | Loss threshold in (0, 100]. Equality triggers degradation. |
| `--rounds` | continuous | Optional positive integer limit. |

Each JSON line contains both WANs, UTC timestamps, effective configuration and round duration. Each WAN includes its source, peer, expected interface, route verification, ICMP counts/RTT/loss, DNS rcode/answer, HTTP code/body, check durations, health and reasons. The first observation reports a transition from null. Later observations report transitions only on state changes. See the [classification rules](ARCHITECTURE.md).

A second terminal can use the Phase 1 commands to select a route, impair a path or stop/restart a test service during observation. Stop the observer before namespace cleanup. The helper checks for remaining namespace users. To reproduce the unprivileged parser, policy and process-lifecycle tests, run `python3 -m unittest discover -s tests -p 'test_phase2.py' -v`.

## Phase 3 controller

From an ordinary WSL terminal in the repository root, use one command for the Phase 3 installation and live acceptance. Start with the verified Phase 2 helper installed and the lab absent.

```bash
bash tests/run_phase3_live.sh
```

The script packages the controller and the Phase 2 probe code with Python zipapp, installs the reviewed archive and helper, then runs the fault scenarios. Allow several minutes for the default hold-down and recovery windows. The log at `var/phase3-live.log` contains decisions, route lookups, independent HTTP samples, capture summaries, timings and the final host-inventory comparison.

After installation, start an operating session with the following commands.

```bash
lab=/usr/local/lib/netpilot/netpilot-lab
sudo "$lab" setup
sudo "$lab" start
sudo "$lab" controller
```

The foreground controller writes JSON Lines. A decision includes the round, previous and observed new route, target, both health states, streaks, remaining hold-down, reason and outcome. A verified route event includes the forwarded client lookup and its verification timestamp. To verify actual client delivery, use `sudo "$lab" check client` or `sudo "$lab" capture` in a second terminal.

| Controller option | Default | Effect |
| --- | --- | --- |
| `--failures N` | 3 | Consecutive unhealthy active-WAN rounds required for failover |
| `--eligible N` | 3 | Consecutive healthy alternate-WAN rounds required for failover |
| `--recovery N` | 6 | Consecutive healthy primary rounds required for elective return |
| `--hold-down S` | 30 s | Minimum wait after startup, resynchronization, verified change or failed write attempt |
| `--no-auto-failback` | Automatic return enabled | Require an eligible operator request for elective return. Emergency failover from an unhealthy backup stays enabled. |
| `--retain-degraded` | Degraded counts as unhealthy | Only down counts toward the active-WAN failure threshold. Only healthy qualifies as a destination. |

The controller also accepts the monitor's interval, protocol timeout, latency threshold, loss threshold and finite round limit. In a second terminal, an operator can inspect the actual route, request a primary return, and stop the controller. A request is evaluated once on a decision round. Inspect the JSON event for eligibility or hold-down. A manual `select` is a direct operator override and starts a new controller qualification period.

```bash
lab=/usr/local/lib/netpilot/netpilot-lab
sudo "$lab" status
sudo "$lab" request-failback
sudo "$lab" stop-controller
```

Wait for the foreground controller to exit before `sudo "$lab" cleanup`. A second launch or cleanup while the controller holds its lease is refused. On an uncertain route action, inspect `status` and the client path. Restarting begins with a new kernel read-back and the full hold-down.

## Phase 4 backend

For a clean acceptance run, use the existing Phase 3 installation with the lab absent. Run the following once from the repository root as the ordinary WSL operator.

```bash
bash tests/run_phase4_live.sh
```

This creates or reuses the project virtual environment, installs locked dependencies and updates the installed helper and controller archive. The live driver uses a temporary SQLite directory, a loopback port allocated by the OS, real primary outage and recovery, requested failback, client captures and a process restart. It writes `var/phase4-live.log` and checks host inventory and cleanup. Test settings and measurements are confined to the temporary directory. The log includes each controller decision and a separate summary when the polled API state changes. Match the session and round to compare them. Check `measured` against validated `states`, `fresh_for_s` at validation, `reset_reasons`, `detail`, `config_revision`, and the post-decision counters `good_after` and `bad_after`. Switch decisions show the streaks before reset. The API withholds those pre-switch streaks. Compare UTC labels with `completed_mono` and `duration_ms` when investigating clock steps.

For normal use after installation, start the HTTP process from the repository root in one terminal.

```bash
.venv/bin/python -m uvicorn backend.api.app:app --host 127.0.0.1 --port 8000
```

For a backend-only environment, install dependencies with `python3 -m venv .venv` followed by `.venv/bin/python -m pip install -r backend/requirements.lock`. Run the API under your ordinary user account. The default data directory is `var/api`. Override it with `NETPILOT_DATA` pointing to a private operator-owned directory (0700). Retention is 30 days, configurable with `NETPILOT_RETENTION_DAYS` from 1 to 365. The database and operator token stay in that directory.

In a second terminal, use the same WSL operator account for the existing lab commands and opt into the API connection.

```bash
lab=/usr/local/lib/netpilot/netpilot-lab
sudo "$lab" setup
sudo "$lab" start
sudo "$lab" controller --api
```

Inspect `curl -s http://127.0.0.1:8000/api/status` or stream updates with `curl -N http://127.0.0.1:8000/api/live`. See the [API reference](API.md) for operator authentication, history filters and the configuration revision protocol. The controller can continue during API restarts. To shut down, use `sudo /usr/local/lib/netpilot/netpilot-lab stop-controller`, wait for the controller to exit, then run `sudo /usr/local/lib/netpilot/netpilot-lab cleanup`. Use Ctrl-C in the Uvicorn terminal.

## Phase 5B dashboard checks

Use the Phase 4 installation, project virtual environment and `cd frontend && npm ci` dependencies. Browser checks use Playwright Chromium, `CHROMIUM_PATH` or the existing local WSL review browser under `var/browser`. From the project root, run these unprivileged checks with the lab absent.

```bash
.venv/bin/python tests/phase5b_browser.py
(cd frontend && node tests/live.mjs --fixture)
```

The first command uses an isolated API database and a real loopback stream. The second serves synthetic snapshots only to a test browser. Its images stay under `var/phase5b/fixtures/`.

For live acceptance, stop other NetPilot servers and begin with an absent lab. As the ordinary WSL operator run one command from the root.

```bash
bash tests/run_phase5b_live.sh
```

The script prompts for sudo and reuses the installed, source-checked Phase 4 helper and controller. It uses a temporary database and loopback servers. The Phase 4 driver injects an outage, verifies backup forwarding, restores the primary and requests eligible failback. Chromium receives only read access through the Vite proxy. It checks increasing rounds against the browser's actual SSE events, route selection, path motion, failure and recovery progress and hold-down. Expect five PNGs under `var/phase5b/live/` and both Phase 4 and 5B passes in `var/phase5b-live.log`, including host inventory and cleanup verification. Check the log for the current run before using any images as evidence.

## Phase 5C history checks

Use the installed Phase 4 lab, Python environment, frontend dependencies and Chromium from the Phase 5B checks. Stop other NetPilot servers and start with an absent lab. From the project root, the following ordinary-user check uses a disposable database with synthetic test records only.

```bash
.venv/bin/python tests/phase5c_browser.py
```

For genuine WSL acceptance, run this single command in the operator terminal.

```bash
bash tests/run_phase5c_live.sh
```

The script requests sudo for the reviewed helper. A temporary database and loopback servers isolate the run. It injects 250 ms of delay on standby, restores the link and waits for actual qualification before the primary outage. The Phase 4 driver verifies failover and requested failback using client traffic and packet captures. The browser checks the charts, confirmed markers, event details and filtering. Expect the final Phase 5C pass and unchanged host inventory in `var/phase5c-live.log`. Inspect `overview.png`, `monitoring.png` and `events.png` in `var/phase5c/live/`. Test screenshots stay separate in `var/phase5c/fixtures/`.

## Phase 5D operator controls

### Installation and live acceptance

Use the existing Phase 4 installation, project virtual environment, frontend dependencies and Playwright Chromium. Review the helper and controller changes first. Stop other NetPilot processes and start with the lab absent. Run this once as your ordinary WSL operator.

```bash
cd ~/projects/NetPilot && bash tests/run_phase5d_live.sh
```

This refreshes the root-owned helper and controller archive using interactive sudo, then runs a temporary API, database and browser. It starts the real lab, exercises the dashboard, checks client HTTP captures, restarts the API and cleans up. Inspect `var/phase5d-live.log` for the final PASS and host inventory comparison. The browser writes `simulation.png`, `policy.png`, `impairment.png`, `outage.png`, `recovery.png`, `simulation-mobile.png` and `policy-mobile.png` under `var/phase5d/live/`. Use only files from the successful run. The separate command `.venv/bin/python tests/phase5d_browser.py` uses synthetic probes and an actuator double and writes to `var/phase5d/fixtures/`.

### Interactive demonstration

After refreshing the installation, use separate ordinary WSL terminals. First start the API.

```bash
cd ~/projects/NetPilot
.venv/bin/python -m uvicorn backend.api.app:app --host 127.0.0.1 --port 8000
```

Start the lab and keep its foreground controller running. Omit `--simulation` when dashboard fault injection is unnecessary.

```bash
lab=/usr/local/lib/netpilot/netpilot-lab
sudo "$lab" setup && sudo "$lab" start && sudo "$lab" controller --api --simulation
```

Start the dashboard.

```bash
cd ~/projects/NetPilot/frontend
npm run dev
```

Open [Overview](http://127.0.0.1:5173/). In a private terminal read `cat ~/projects/NetPilot/var/api/operator.token` (or the token in your configured data directory). Unlock Simulation Lab or Policy with that token. Keep it out of recordings and logs. Use Lock or reload to clear it. Enter sudo credentials only in the terminal.

1. Record the existing policy. For a requested return, disable automatic failback. To keep the primary active while demonstrating moderate latency, temporarily uncheck **Count degraded rounds as unhealthy**. Save and wait for **Controller applied**. Changes restart qualification and preserve an existing longer hold-down. Cancel reloads saved settings. Restore defaults stages edits until Save. If the revision changes elsewhere, cancel and review the latest settings.
2. On Overview open **Simulation Lab**, verify the route and choose Primary. Set 250 ms delay, apply and confirm. Watch subsequent measured RTT. Remove delay, apply 40% loss and check measured loss across several rounds. Remove loss and wait for healthy readings. Sliders only edit a draft. Switching WANs discards that draft.
3. Choose Outage (100% loss) and observe failover when the controller qualifies the backup. Restore clears both impairments on that WAN. Wait for healthy primary rounds and the end of hold-down, then request failback when eligible. With automatic return enabled, observe the controller's return instead.
4. **Reset all faults** clears delay and loss on both peers without selecting a route. Check the applied values, fresh samples and actual route. Restore the original policy and lock the panel. Settings persist after shutdown.

A confirmed profile describes the applied queue configuration. The accompanying measurements can predate it. Check Events for the action outcome if communication is interrupted. A reset runs sequentially and can fail partway through. If the journal is incomplete or a resource conflicts, inspect `sudo /usr/local/lib/netpilot/netpilot-lab status` and the manifest as described above before retrying. Closing the tab leaves the lab running.

### Stop the demonstration

From another terminal, stop the controller and wait for the foreground command to exit before cleanup.

```bash
sudo /usr/local/lib/netpilot/netpilot-lab stop-controller
sudo /usr/local/lib/netpilot/netpilot-lab cleanup
```

Stop Vite and Uvicorn with Ctrl-C in their terminals.

## Phase 5E reports and presentation

Use the [existing startup and shutdown procedure](#interactive-demonstration). Reports works with retained data while the controller is offline. Select a preset range or apply local From and Until values up to 31 days apart. Confirm the displayed timezone and period. Refresh to regenerate a rolling period. The [calculation notes](ARCHITECTURE.md#phase-5e-reporting) cover missing values and limitations.

- Select **Print / Save PDF** and choose Save as PDF in the browser. Use A4 portrait at default scale with browser headers and footers off. Chromium was used for layout checks.
- **Measurements CSV** and **Events CSV** export the selected period, including records outside the visible chart or page. On Events, choose a type first to export that subset. Timestamps in CSV are UTC. Cancel an export or narrow the period if needed. Keep downloaded operational data private.
- On Overview, expand the topology for presentation. Use the fullscreen button where available. Escape closes the active dialog. Some browsers leave fullscreen on the first Escape. Simulation Lab in this view uses the same operator session and confirmation step.
- Select the target WAN and a preset. High latency stages 250 ms and 0% loss. Packet loss stages 0 ms and 40%. Unstable connection stages a fixed 150 ms and 20% loss. Complete outage stages 0 ms and 100%. Restore normal stages 0 ms and 0%. During a stale round the editor is hidden. A pending edit returns only for the same session, WAN and profile revision. Review the values before choosing Apply settings and confirming. Observe the subsequent measurements. The helper requires the Phase 5D terminal opt-in for every simulation.

### Verification

From the project root, `.venv/bin/python tests/phase5d_browser.py --phase5e` uses synthetic probes and an actuator double in an isolated database. Its screenshots and exports stay under `var/phase5e/fixtures/`. To reproduce the archived example, `.venv/bin/python tests/phase5e_archive.py` reads the retained `var/phase2-live.log` into a disposable database, preserving observations and recorded health transitions. The original observer runs have separate session labels. It exports the 2026-12-17 10:23–10:25 Asia/Karachi window to `var/phase5e/recorded/`. This local replay depends on the archived log and its dates being inside API retention.

For fresh WSL acceptance, use the installed Phase 5D helper and controller archive. Stop other NetPilot processes, start with the lab absent and run one command in your ordinary WSL terminal.

```bash
cd ~/projects/NetPilot && bash tests/run_phase5e_live.sh
```

The script checks the installed files against the checkout and uses interactive sudo for the existing helper. The browser, API and temporary database run under the ordinary operator. Look for `PASS Phase 5E live acceptance` and the host inventory comparison in `var/phase5e-live.log`. Review `NetPilot.pdf`, both full CSVs, `filtered.csv`, `summary.json` and the screenshots in `var/phase5e/live/`. The controller can collect additional samples after report generation. Compare exported counts against the fixed report period in `summary.json`.

### Interrupted Phase 5E acceptance

Preserve the failed log and live artifacts before any rerun. Leave the lab intact and collect the inventory as the ordinary WSL operator.

```bash
cd ~/projects/NetPilot && sudo -v && .venv/bin/python tests/phase5e_diagnose.py
```

The diagnostic reads protected metadata with fixed system commands. It checks namespace identities before querying links, IPv4 addresses, routes and PIDs. Review the private `var/phase5e/diagnostic-*/inventory.json` against the setup fingerprints, journal intent and host baseline. A missing peer, extra device or changed fingerprint requires investigation. A familiar interface name does not establish ownership. Never edit the journal or manually remove links to satisfy the check.

Only resume through the installed helper after the inventory has been reconciled. Verify cleanup, absent lab state and the host comparison before starting another trial. The acceptance driver records action submissions and response codes without authorization headers. A failed cleanup stops the test, attempts read-only diagnostics with the existing sudo ticket and preserves any earlier browser error.

## Phase 6 reliability acceptance

Run from an ordinary interactive WSL terminal with the reviewed Phase 5E installation and a clean lab. Keep the machine awake and the terminal open. Avoid concurrent lab commands, dashboard actions and WSL restarts. Allow about 43–50 minutes, including the uninterrupted 30-minute baseline.

```bash
cd ~/projects/NetPilot && bash tests/run_phase6_live.sh
```

The wrapper checks the installed controller archive against the source and requires the existing helper to report an absent lab. With interactive sudo it installs the reviewed Phase 6 helper over the known Phase 5E version if needed. It leaves the archive, policy defaults, sudoers, networking capabilities and packages unchanged. During the trial the ordinary driver validates the same terminal's cached sudo ticket about once per minute. No refresh job survives the run. If the ticket cannot be renewed noninteractively the trial fails. Stay available for an interactive cleanup prompt.

The driver uses an isolated loopback API, temporary operator token and private database. It prints a milestone for each scenario and about once per minute during baseline. It checks the [Phase 6 gates](TEST_PLAN.md#phase-6-reliability-validation) before printing `PASS Phase 6 live acceptance`. Only the installed helper runs with lab privileges. The extended client and controller workers run as UID 65534.

- Retain the unique `var/phase6/validation-*.log` and the corresponding printed `var/phase6/run-*/` directory. These contain local network evidence. Keep them out of Git.
- Review `summary.md` for the presentation and `summary.json` for per-cycle times, counters, captures and observed metrics. The two controller JSONL files, `client.jsonl`, `timeline.jsonl` and `netpilot.sqlite3` support independent reconciliation. Keep any companion WAL with the database. Capture summaries retain counts and packet examples. Full packet payloads are not stored.
- To interrupt, press Ctrl+C once and let cleanup finish. The driver closes the controller and witness before guarded cleanup. An interruption invalidates the run. A cleanup refusal preserves the primary error and attempts read-only inventory in the run directory. Leave any disputed resources untouched and follow the [diagnostic procedure](#interrupted-phase-5e-acceptance). A killed terminal or WSL shutdown can prevent finalizers from running. Never resume a partial soak as a pass.

See [Phase 6 results](PHASE6_RESULTS.md) for the verified measurements. The raw inputs and their checksum manifest remain private. For a new run, preserve the matching log and run folder together and verify file integrity before analysis.
