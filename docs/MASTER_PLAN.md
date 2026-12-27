# Master plan

Deliver a repeatable IPv4 dual-WAN demonstration on a single WSL 2 Ubuntu machine. Acceptance requires client traffic to traverse the selected Linux forwarding path while both WANs are measured. One primary and one backup, one client, local services and a single local operator define the minimum scope. Docker, cloud services, paid APIs, physical WANs and OpenWrt are outside the minimum delivery. Continuity is measured with new client requests after a route change. Existing TCP sessions may need to reconnect.

## Requirements and acceptance gates

Each row defines a deliverable and a pass condition. Timing defaults and evidence procedures live in the [test plan](TEST_PLAN.md). Phases 0–6 have met their gates, including [Phase 6 reliability validation](PHASE6_RESULTS.md). [Phase 7A preparation](#phase-7a-preparation) is complete. Phase 7 remains open.

| Phase | Deliverable | Acceptance gate |
| --- | --- | --- |
| 0 — Initialization and master planning | Tool inventory, repository skeleton, safety boundaries, architecture, test plan and decision record | The project guides and ignore file exist. Local document links resolve, all four module directories are tracked and eight acceptance gates are defined. |
| 1 — Isolated virtual dual-WAN laboratory | Four named namespaces, three veth pairs, two independent DNS/HTTP responders, setup, path selection for verification, capture and cleanup | Run setup twice and cleanup twice, ending with zero owned runtime resources. Client ICMP, expected DNS answer and expected HTTP body succeed through each manually selected path. Simultaneous WAN captures confirm the selected path. Host route and interface snapshots match before/after and an ownership collision is refused. |
| 2 — Network monitoring and health checks | Timestamped per-WAN ICMP RTT/loss, DNS and HTTP measurements, freshness and path identity | Collect 12 consecutive rounds for both paths. With either WAN selected, impair only the other WAN and show only its probes degrade. Detect total loss, high RTT and isolated DNS/HTTP failures. Invalid local execution yields unknown. |
| 3 — Automatic failover and failback | Consecutive-check policy, serialized route actuation, configurable failback and hold-down | Pass the threshold, outage, intermittent fault, recovery and dual-outage cases in the test plan. In each sustained single-path fault trial, record one verified switch, successful new client traffic and matching captures. Automatic and operator-requested failback each pass. |
| 4 — Backend API, database and events | FastAPI status, validated configuration, measurements, events and time-range reports backed by SQLite | Persist 12 rounds on each path and a switch. After restart, query the same sample counts, time range and switch reason. Invalid input leaves configuration intact. A retried event has one stored record. Database errors and stale samples are visible. |
| 5 — Dashboard and user controls | Live WAN health, route status, thresholds, failback controls, timeline and report view | Both paths expose age, latency, loss and service status. A confirmed switch appears within two dashboard refreshes. Save a valid setting and read it back. Exercise invalid input, disconnection, empty history and a time-filtered report. Component tests and production build pass. |
| 6 — Integration, reliability and failure testing | Repeatable end-to-end scenarios and evidence bundle | Complete three fault/recovery cycles per WAN, a dual fault, a controller restart, a failed actuator request and a 30-minute baseline soak. Reconcile each confirmed switch with the kernel route, client result, event row and capture. Zero unexpected baseline switches and zero leaked lab resources. |
| 7 — Demonstration, technical report and final delivery | Local runbook, evidence index, report and group demonstration | A second member follows the runbook from a clean lab through baseline, fault, failover, recovery, history and cleanup. Record versions, settings, timings, annotated captures and limitations. Keep contribution records in the private submission. Link each objective to a reproducible observation. |

Phases build in order. The Phase 1 selection operation becomes the fixed actuator used by the Phase 3 controller. Phase 3 can emit structured events to its test harness before Phase 4 adds durable storage. The dashboard consumes the Phase 4 API. Gates 6 and 7 validate the combined system.

## Phase 5D gate

Require authenticated, explicitly confirmed WAN fault profiles, route verification, eligible return and revisioned policy edits. Verify rejection of unauthorized, stale, invalid and competing writes. Pass desktop and mobile browser checks, regressions and the [live operator workflow](TEST_PLAN.md#phase-5d-verification), including captures on both routes, restored baseline, restart and host inventory checks.

## Phase 5E backlog

Carried forward from Phase 5C visual review and implemented in Phase 5E. See the [verification record](PROGRESS.md#phase-5e-reports-and-presentation).

- Show human-readable event details by default and offer raw JSON on demand.
- Improve chart typography and make overlapping WAN lines easier to distinguish.
- Label failover and failback markers clearly at their positions on the chart.
- Refine keyboard focus outlines so they remain visible without covering chart labels.
- Show failed WAN links in red and retain text labels for accessibility.

## Phase 5E gate

Compare full-period aggregates against independent calculations on known fixtures and archived laboratory records. Verify every CSV page, safe cell encoding, time and event filters, unavailable metrics, the A4 print layout and the five visual improvements above. Require desktop and mobile browser evidence for controls, both themes and expanded presentation. The [live acceptance workflow](LAB_RUNBOOK.md#phase-5e-reports-and-presentation) must verify the preset actions, both forwarding paths, report totals, exports, configuration persistence, cleanup and unchanged host inventory before sign-off.

## Phase 6 gate

Implementation and unprivileged checks are recorded in the [progress tracker](PROGRESS.md#phase-6-reliability-and-system-validation). The [validation matrix](TEST_PLAN.md#phase-6-reliability-validation) includes the active-backup setup, interruption during impairment, controlled retry, packet evidence and full baseline. [Live WSL acceptance](PROGRESS.md#phase-6-live-verification) passed on 22 December 2026.

## Phase 7A preparation

**Complete on the existing installation.** The [installation guide](INSTALL.md), [operator walkthrough](DEMO.md), launcher and [independent reproduction worksheet](REPRODUCTION.md) are ready. The operator confirmed the final live check. The [verification record](PROGRESS.md#phase-7a-final-verification) distinguishes the latest baseline from earlier forwarding evidence.

## Phase 7B preparation

Provide a reviewed source-only archive, verified checksums, [installation instructions](INSTALL.md) and an [independent checklist](REPRODUCTION.md). Exercise extraction, dependency installation, builds and unprivileged startup in isolation. Require unchanged host inventory and existing installation files. [Preparation checks](TEST_PLAN.md#phase-7b-portable-kit) support the handoff. The fresh installation and independent human run remain separate acceptance items.

### Remaining Phase 7 work

1. Verify the installation instructions from a fresh installation. Have a second group member independently follow the [test plan](TEST_PLAN.md#phase-7a-demonstration-readiness) from a clean lab through baseline, fault, failover, recovery, history and guarded cleanup. Both checks are pending.
2. Index each objective against reproducible observations. Record versions, settings, timings, annotated packet captures and limitations.
3. Complete the technical report, group demonstration and final delivery. Keep actual contribution records and individual sign-off in the private submission.
