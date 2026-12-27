# NetPilot

**Self-Healing Network and Intelligent WAN Failover System**

NetPilot sends real ICMP, DNS and HTTP traffic over two isolated virtual WANs. Its controller measures latency and loss, changes the lab router’s default route when the active path stays unhealthy, and tracks primary recovery. The local dashboard displays current status and the configured dual-WAN topology.

The [reliability results](docs/PHASE6_RESULTS.md) cover six active-WAN outages, dual failure, restart, actuator recovery and a 30-minute baseline. Standard failover averaged 15.828 s. All 1,799 baseline HTTP requests succeeded. See the [operator runbook](docs/LAB_RUNBOOK.md#phase-6-reliability-acceptance) for reproduction.

**[Phase 7A preparation](docs/PROGRESS.md#phase-7a-final-verification) is complete.** The operator approved the dashboard and confirmed the final live check on the existing installation. [Phase 7B package validation](docs/PROGRESS.md#phase-7b-portable-installation-and-reproduction-preparation) used an isolated extraction on the existing machine. A fresh-machine installation and [independent reproduction](docs/REPRODUCTION.md) remain pending. The full [Phase 7 delivery gate](docs/MASTER_PLAN.md#requirements-and-acceptance-gates) remains open.

## Demonstrate the complete system

**First time here?** Use the [Windows 11 and Ubuntu WSL 2 installation guide](docs/INSTALL.md). For a Git checkout, follow the clone instructions. For the portable kit, keep the three transfer files together. Verify the archive SHA-256 against a separately trusted value before extraction. The source kit contains the dependency lists and launchers. It requires internet access for dependencies and includes no installed environment, Git history or lab data.

**Reproducing the project?** Complete [the independent checklist](docs/REPRODUCTION.md) starting before the lab runs. Record the Git revision or archive hash to identify the tested files.

**Already installed?** Use an ordinary Ubuntu terminal.

```bash
cd ~/projects/NetPilot && ./netpilot start
```

Open [the dashboard](http://127.0.0.1:5173/) after the launcher confirms a fresh round. The [demo runbook](docs/DEMO.md) covers private unlock, expected timings, fault scenarios, both return modes, controls, exports and recovery. In the original terminal type `status`, `capture` on a healthy route, or `stop` for guarded shutdown. Stay for any sudo prompt. The launcher uses private `var/demo/` data and the built frontend. Use the [independent checklist](docs/REPRODUCTION.md) for a second member's run.

The developer commands below run the components separately. Stop the demo first.

## Local backend

From the repository root, use an ordinary WSL account.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.lock
.venv/bin/python -m uvicorn backend.api.app:app --host 127.0.0.1 --port 8000
```

Open [interactive API docs](http://127.0.0.1:8000/docs). History is available with the lab stopped. For fresh observations, install the reviewed helper and controller archive and run the lab with `controller --api` as described in the [operator runbook](docs/LAB_RUNBOOK.md#phase-4-backend). The existing standalone `monitor` and `controller` commands remain available.

## Live dashboard

Start the local backend above. In a second WSL terminal run the following from the repository root.

```bash
cd frontend
npm ci
npm run dev
```

Open [NetPilot](http://127.0.0.1:5173/). No lab setup or sudo is required. Stop each process with Ctrl-C. Vite proxies the status, live, measurements, events, reports, operator, config and action endpoints to the local API on port 8000. A standalone production build requires equivalent same-origin routing.

Select a device for details or expand the topology for presentation. Check the monitoring indicator beside the NetPilot logo before reading each WAN’s round-trip time (RTT) and packet loss. Escape closes the current dialog. A solid line shows the confirmed route. Moving markers indicate that the selected path passed ICMP, DNS and HTTP checks. They convey direction only. Standby paths stay dashed. Red WAN links indicate a down observation. The controller supplies all progress values. During counter resets the dashboard waits for the next evaluation.

An online backend can have an offline controller. The dashboard opens a read-only event stream after initial synchronization and stores only the theme preference locally. Overview shows five minutes of latency or loss and recent events. Monitoring compares both paths and their health over five minutes to 24 hours, or a custom range up to 31 days. Hover or tap a point to inspect readings. With keyboard focus, use the arrow keys to inspect and Escape to dismiss the tooltip. Select Follow latest to return to the newest measurement.

A temporary banner announces newly confirmed failover and failback. Recent events keeps the record after the banner closes. Closely spaced chart markers share a count label. Each line still marks the recorded switch time.

Expand repeated routing decisions to see individual rounds within each page. The count and observed span cover those records only. Events supports time and type filters, readable summaries, optional technical JSON, paging and filtered CSV export. Times use the browser’s local timezone. A blank latency segment can represent missing replies. Check measured loss, probe outcomes and collection gaps before interpreting it.

Open **Simulation Lab** on Overview to inspect applied delay and loss, verify a route or request eligible failback. Fault changes require a controller started explicitly with `--api --simulation`. Use **Policy** to stage, save and check the applied monitoring and routing settings. Unlock with the local API operator token. Never enter your sudo password in the browser.

**Reports** compares stored observations for a fixed period, including state counts, latency and loss, coverage, confirmed switches and operator outcomes. Choose **Print / Save PDF** for A4 portrait with **Headers and footers** off to omit browser URLs. Download measurements and events separately as CSV for all matching rows, including every grouped decision. The [calculation notes](docs/ARCHITECTURE.md#phase-5e-reporting) explain gaps and missing values.

Use **Expand topology** for the classroom view with recent switches, current metrics, fullscreen where supported and access to Simulation Lab. Choosing a preset stages its exact values. Apply and confirm to change an authorized laboratory WAN.

From `frontend/`, run `npm run lint`, `npm test` and `npm run build` (includes TypeScript checking). For browser review, install Chromium with `npx playwright install chromium` or set `CHROMIUM_PATH` to a compatible executable. With the API running, `npm run test:browser` starts a temporary Vite server and writes screenshots to `var/phase5b/`. See the [dashboard checks](docs/LAB_RUNBOOK.md#phase-5e-reports-and-presentation) for isolated and live verification.

| Directory | Responsibility |
| --- | --- |
| `lab/` | Namespace lifecycle, isolated test services, fault injection, route actuator and capture |
| `backend/` | Probe scheduler, health policy, controller, storage and FastAPI |
| `frontend/` | React, TypeScript and Vite dashboard and component tests |
| `tests/` | Python unit, integration and opt-in Linux networking tests |
| `docs/` | Design, verification and project records |

## Sharing a copy

Distribute only reviewed source, lockfiles and documentation. Keep local credentials, databases, packet captures, raw logs, screenshots, generated reports and signed worksheets private. Use `var/` for run evidence and keep academic material in a separate private location. Ignore rules do not protect files already tracked or included in a manual folder copy. Review filenames, document properties and visible content before sharing any example.

## Project documents

- [API reference](docs/API.md)
- [Master plan and phase gates](docs/MASTER_PLAN.md)
- [Architecture, dependencies and installation strategy](docs/ARCHITECTURE.md)
- [Network design and resource ownership](docs/NETWORK_DESIGN.md)
- [Test plan and evidence requirements](docs/TEST_PLAN.md)
- [Validation record and current status](docs/PROGRESS.md)
- [Decision record](docs/DECISIONS.md)
- [Contributor instructions](AGENTS.md)
