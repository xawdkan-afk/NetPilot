# Phase 6 results · NetPilot reliability

**All acceptance gates passed on 22 December 2026.** Six standard active-WAN outages switched within the 20-second target. The slowest took **15.877 s**. The independent client saw 16 failed requests per outage. No sampled request failed during automatic return or the 30-minute baseline.

The 42 min 6.357 s WSL 2 trial used real kernel routes, isolated WAN services, five-echo probes every five seconds and a separate HTTP client sampling about once per second. Three unhealthy rounds and three healthy alternate rounds qualified emergency switching. Automatic return required six healthy primary rounds and a 30 s hold-down. The driver disabled elective return only for the three active-backup trials and restored defaults before the dual outage.

## Timing results

| Monotonic duration in seconds | Trials | Mean | Minimum | Maximum |
| --- | ---: | ---: | ---: | ---: |
| Detection of single-path outage | 6 | 5.754 | 5.693 | 5.838 |
| Primary failure → backup | 3 | 15.861 | 15.838 | 15.877 |
| Backup failure → primary | 3 | 15.796 | 15.773 | 15.811 |
| **Standard failover** | **6** | **15.828** | **15.773** | **15.877** |
| First successful HTTP after verified failover | 6 | 16.512 | 16.417 | 16.569 |
| Gap between successful responses around failures | 6 | 17.006 | 17.001 | 17.011 |
| Detection of restored path | 6 | 1.802 | 1.705 | 1.896 |
| **Standard automatic failback** | **3** | **31.933** | **31.887** | **31.978** |
| All failovers including the deliberately refused first write | 7 | 20.683 | 15.773 | 49.814 |
| All automatic failbacks including the actuator trial | 4 | 32.148 | 31.887 | 32.793 |

Calculated from unrounded timestamps. Detection runs from command acknowledgement to first affected round completion. Switching ends at verified kernel read-back. HTTP restoration uses the first successful response to a request started after verification, timed from fault acknowledgement. The success gap spans the last successful completion before a burst of failures to the next successful completion. It bounds the observed interruption at sampling resolution. Exact continuous downtime and survival of existing TCP connections were not measured.

## Client impact by scenario

| Scenario | Successful | Failed | Success gap (s) | Switch event IDs |
| --- | ---: | ---: | ---: | --- |
| Primary outage 1 | 34 | 16 | 17.002 | 8 → 10 |
| Primary outage 2 | 34 | 16 | 17.008 | 12 → 14 |
| Primary outage 3 | 34 | 16 | 17.005 | 16 → 18 |
| Backup outage 1 | 29 | 16 | 17.011 | 23 |
| Backup outage 2 | 29 | 16 | 17.006 | 27 |
| Backup outage 3 | 29 | 16 | 17.001 | 31 |
| Both WANs down | 1 | 16 | 16.996 | Route held |
| Controller restart with standby down | 12 | 0 | — | Route held |
| Controlled actuator refusal and retry | 35 | 50 | 51.013 | 51 → 53 |
| Uninterrupted baseline | 1,799 | 0 | — | None |
| Remaining setup, qualification and inter-trial traffic | 324 | 0 | — | Manual setup 21, 25, 29 |
| **Whole witness stream** | **2,360** | **162** | | **2,522 requests** |

Single-WAN windows run from fault acknowledgement through the first verified return response or the sixth healthy backup round and subsequent client success. Each includes one first successful failover response. Primary restoration added 33 successes per ordinary trial, backup restoration added 28 and the actuator trial added 34. The dual window ends with the first success after restoration. Restart covers the standby impairment, including five successes between the final pre-stop and first post-restart observations. Baseline counts request starts within the measured interval. Remaining traffic is the residual. Capture checks and controller HTTP probes are separate from this client stream.

All 162 failures were connectivity losses during injected faults (96 standard, 16 dual, 50 actuator). The client recorded no HTTP response for these requests. Every success returned HTTP 200 with the selected WAN identity. No unexpected client failures or route changes were found.

## Forwarding reconciliation

All 30 paired captures showed client traffic only on the selected interface, with request and response examples. Each capture check also returned 2/2 ICMP replies, DNS A 192.0.2.80 and the expected HTTP body. The table gives packet counts on primary / backup, including any concurrent witness traffic. The kernel used r-w1 via 10.77.1.2 or r-w2 via 10.77.2.2 for traffic arriving on r-lan.

| Outage | Failover round | Time (s) | Packets P / B | Return round | Time (s) | Packets P / B |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Primary 1 | 10 | 15.838 | 0 / 25 | 17 | 31.936 | 25 / 0 |
| Primary 2 | 27 | 15.877 | 0 / 24 | 34 | 31.978 | 24 / 0 |
| Primary 3 | 44 | 15.867 | 0 / 24 | 51 | 31.887 | 25 / 0 |
| Backup 1 | 62 | 15.803 | 25 / 0 | — | — | — |
| Backup 2 | 78 | 15.811 | 25 / 0 | — | — | — |
| Backup 3 | 95 | 15.773 | 26 / 0 | — | — | — |
| Actuator trial, second session | 17 | 49.814 | 0 / 25 | 24 | 32.793 | 12 / 0 |

Backup recovery retained the preferred primary. All ordinary switches occurred on the third bad round with a qualified alternate and expired hold-down. Every automatic return occurred at the first eligible evaluation.

## Recovery and failure containment

- **Dual loss.** Commands were acknowledged 0.241 s apart and overlapped for 16.255 s. Both paths were down after 5.641 s. Events 37–39 held primary for three consecutive rounds. The first primary HTTP success followed restoration by 0.285 s. Both paths measured healthy after 2.363 s.
- **Controller restart.** The API marked data stale and cleared its current route while offline. The new session read primary from the kernel, observed the continuing backup outage with a fresh failure count of one and had 26.947 s of startup hold-down remaining. The stop request to first new round took 4.575 s. The cross-session observation interval was 4.865 s.
- **Actuator trial.** Event 49 refused the first selection 15.808 s after fault acknowledgement. The old route remained verified. The retry followed 34.005 s later after requalification. The helper deliberately discarded the write acknowledgement. Event 51 reconciled the actual backup route by read-back and HTTP succeeded at 50.759 s. This planned delay is excluded from ordinary timing. Separate unprivileged tests covered total loss of the controller reply.
- **Measurement semantics.** Of 1,010 WAN observations, 974 were healthy, 35 down and one degraded. All 36 impaired observations had 100% measured echo loss and null RTT. In second-session round 17, HTTP connection failure, DNS timeout and ICMP unreachability produced degraded under the existing classifier. The degraded round counted as unhealthy. No operational readings were imputed.

## Baseline and cleanup

Second-session rounds 31–391 spanned **40,280.905478329 − 38,480.905232669 = 1,800.000245660 s** on the monotonic clock. All 361 rounds on both WANs were healthy. The largest round interval was 5.088 s. All 1,799 primary client requests succeeded, giving **100% sampled availability**. The maximum start interval was 1.0261 s. Sampling overhead explains why the observation count is below 1,800. No switch, missing measurement or collection gap occurred.

| Baseline WAN | Mean RTT (ms) | Min–max RTT (ms) | Mean packet loss |
| --- | ---: | ---: | ---: |
| Primary | 0.047537 | 0.021–0.119 | 0% |
| Backup | 0.045543 | 0.023–0.157 | 0% |

SQLite passed integrity checking. Two startup frames and 505 consecutive decisions (113 + 392) matched 507 stored frames, 1,010 measurement rows and 53 events. One replayed verification UUID produced one confirmed action. There were zero missing sequences and zero logged collection gaps. The controlled session boundary is reported separately.

Both cleanup calls returned absent. All four registered service workers exited. The controller, witness and API stopped. The driver verified unchanged host links, IPv4 and IPv6 routes and unrelated namespace identities. A separate read-only check found no namespace handles, lab runtime or API socket.

## Evidence and limits

The [WSL validation procedure](LAB_RUNBOOK.md#phase-6-reliability-acceptance) produces a log, controller traces, client and operation timelines, SQLite data and summaries. Checksums covered all eight original files. The review used immutable database access. Capture evidence retains counts and packet examples. The raw files remain private. These isolated virtual WAN results do not establish production availability or behavior across physical providers.
