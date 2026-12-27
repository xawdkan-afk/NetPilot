![NetPilot](docs/media/netpilot.webp)

# NetPilot

[![Application checks](https://github.com/xawdkan-afk/NetPilot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/xawdkan-afk/NetPilot/actions/workflows/ci.yml)
[![Ubuntu 24.04 on WSL 2](https://img.shields.io/badge/WSL_2-Ubuntu_24.04-4F46E5)](docs/INSTALL.md)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB)](backend/requirements.lock)
[![Node.js 24](https://img.shields.io/badge/Node.js-24-24734E)](frontend/package.json)
[![License MIT](https://img.shields.io/badge/License-MIT-2563EB)](LICENSE)

**Automatic dual-WAN failover and recovery in a local Linux lab.**

NetPilot tests both connections, switches traffic to a healthy backup when the primary fails, and switches back when the primary stays healthy. You can disconnect a virtual link from the dashboard and verify the change with a client request and packet captures.

[Install](#get-started) · [Try a failover](#watch-traffic-switch) · [View results](#measured-results) · [Architecture](docs/ARCHITECTURE.md) · [API](docs/API.md) · [Contribute](CONTRIBUTING.md)

![NetPilot confirms automatic return to the primary WAN. Both links are healthy and the cyan line shows the active path.](docs/media/wan-failback.webp)

The dashboard recorded a switch to backup at **19:18:21 UTC** and an automatic return to primary at **19:21:24 UTC**. The time between events includes the simulated outage.

<details>
<summary>See the earlier outage and the switch to backup</summary>

The primary link showed 100% packet loss. The purple line traces the new route through the healthy backup. The client kept the same gateway and service address.

![Dashboard during failover with the primary WAN down, the backup active and the route change in Recent events.](docs/media/wan-failover.webp)

</details>

> **Lab scope** · The experiment runs on one machine using Linux network namespaces and real kernel routes. Faults affect the virtual links inside the lab. Your home internet connections stay outside the experiment.

## How it works

```mermaid
flowchart LR
  client["Client · 10.77.0.2"] --> router["Router · 10.77.0.1"]
  router -->|Primary| a["WAN 1 · 10.77.1.2"]
  router -.->|Standby| b["WAN 2 · 10.77.2.2"]
  a --> x["HTTP and DNS · 192.0.2.80"]
  b --> y["HTTP and DNS · 192.0.2.80"]
```

Both virtual providers host a copy of the same service in separate namespaces. The client always uses the same address. The HTTP response says `primary` or `backup`, so you can see which path served the request.

1. **Probe both links.** Every five seconds the monitor checks ping, DNS and HTTP through each WAN independently.
2. **Decide when to switch.** With the default policy, the active link must have three consecutive unhealthy rounds. The alternate needs three healthy rounds. If neither qualifies, the router keeps its current route.
3. **Verify the change.** The controller checks the route Linux actually installed. A separate client request and a capture on both WAN interfaces can confirm delivery.
4. **Return to primary.** Automatic failback requires six consecutive healthy primary rounds and an expired 30-second hold-down. These timers can overlap.

The React dashboard shows live measurements and routing events from a FastAPI service. SQLite stores the history for charts, CSV exports and printable reports. An authenticated operator can inject latency, packet loss or an outage to exercise the controller.

## Get started

Use **Ubuntu 24.04 on WSL 2**, Python 3.12 and Linux Node.js 24. You need interactive sudo for the lab helper. The dashboard and API run as your regular user.

**First installation** · Follow [steps 1 and 2 of the installation guide](docs/INSTALL.md) for WSL and system packages. On a fresh machine, clone into an unused directory.

```bash
mkdir -p ~/projects
git clone https://github.com/xawdkan-afk/NetPilot.git ~/projects/NetPilot
```

For a Git checkout, skip the portable archive extraction section. Continue at [Build the dashboard and Python environment](docs/INSTALL.md#build-the-dashboard-and-python-environment), then complete the helper checks and installation in steps 4 and 5. Review the privileged helper before installing it.

**Already installed** · Run the following in Ubuntu.

```bash
cd ~/projects/NetPilot && ./netpilot check && ./netpilot start
```

Open [the local dashboard](http://127.0.0.1:5173/) when the launcher is ready. Keep the launcher terminal open. Use the [operator guide](docs/DEMO.md#start-and-unlock) to unlock Simulation Lab privately.

## Watch traffic switch

Wait for both links to be healthy, backup eligibility to reach 3/3 and hold-down to reach zero. Leave automatic failback enabled. Type `capture` in the launcher at each stage.

| What you do | What to look for | Client result |
| --- | --- | --- |
| Check the starting route | Primary active | HTTP 200 · `primary` |
| Select **Primary → Outage** and confirm | Backup takes over after qualification | HTTP 200 · `backup` |
| Select **Primary → Restore** and confirm | Primary recovers and takes over again | HTTP 200 · `primary` |

A successful capture shows client packets only on the selected WAN. The monitor keeps probing both paths. Open **Events** to compare the switch times with the **Monitoring** graphs.

**Finish safely** · Reset any remaining faults, then type `stop` in the launcher. Wait for the lab cleanup and server shutdown messages. Closing the browser leaves the lab running.

## Measured results

Six standard outages in the isolated WSL 2 lab all met the **20-second route-switch target**. The longest took 15.877 seconds. Each outage interrupted client requests, even though the router recovered automatically.

| Measurement | Result | Sample |
| --- | ---: | --- |
| Mean failure detection | 5.754 s | 6 outages |
| Mean verified failover | 15.828 s | 3 outages per active WAN |
| Mean time from fault to first successful HTTP response | 16.512 s | 6 outages |
| Mean automatic return after restoration | 31.933 s | 3 primary recoveries |
| Successful baseline requests | 1,799 / 1,799 | 30 minutes |
| Forwarding checks matching the selected route | 30 / 30 | Paired captures in the reliability run |

A separate trial deliberately refused the first route update. The retry succeeded after **49.814 seconds** from fault injection. The timing averages above exclude that exceptional trial. Sampling was roughly once per second. Physical ISP performance and survival of existing TCP sessions remain untested.

[Read the measurements and limitations](docs/PHASE6_RESULTS.md) · [Reproduce the experiment](docs/REPRODUCTION.md)

## Explore the project

| If you want to… | Start here |
| --- | --- |
| Run the full demonstration | [Demo walkthrough](docs/DEMO.md) |
| Understand the interfaces and routes | [Network design](docs/NETWORK_DESIGN.md) |
| See how the controller, helper and API interact | [Architecture](docs/ARCHITECTURE.md) |
| Inspect endpoints and live updates | [API reference](docs/API.md) |
| Troubleshoot or clean up a lab | [Operator runbook](docs/LAB_RUNBOOK.md) |
| Check the validation criteria | [Test plan](docs/TEST_PLAN.md) |
| Read the original project overview | [Project guide](PROJECT.md) |

Read the [security guidance](SECURITY.md) before sharing diagnostics or reporting a vulnerability.

## License

NetPilot is available under the [MIT License](LICENSE).
