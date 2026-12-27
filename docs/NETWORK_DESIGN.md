# Network design

Phase 1 implements the following IPv4 lab. See the [runbook](LAB_RUNBOOK.md) for commands and the [progress tracker](PROGRESS.md) for executed checks. All addresses below exist only inside named lab namespaces. The WAN peers each represent a provider gateway and its local test destination. Each peer terminates packets in its own network stack. Only the router forwards packets.

```text
                                  r-w1 ── w1-edge  np-wan1 (primary)
np-client  c-lan ── r-lan  np-router
                                  r-w2 ── w2-edge  np-wan2 (backup)
```

## Address and route inventory

| Namespace | Interface and address | Routes and role |
| --- | --- | --- |
| np-client | c-lan 10.77.0.2/30 | Default via 10.77.0.1. Origin of demonstration traffic. |
| np-router | r-lan 10.77.0.1/30, r-w1 10.77.1.1/30, r-w2 10.77.2.1/30 | IPv4 forwarding enabled here. Initial default via 10.77.1.2 dev r-w1. Backup selection replaces that same default via 10.77.2.2 dev r-w2. |
| np-wan1 | w1-edge 10.77.1.2/30, lo 192.0.2.80/32 | Return route for 10.77.0.0/30 via 10.77.1.1. Primary test services. |
| np-wan2 | w2-edge 10.77.2.2/30, lo 192.0.2.80/32 | Return route for 10.77.0.0/30 via 10.77.2.1. Backup test services. |

Bring up loopback in all four namespaces. Create each veth pair directly between its two owners. Use static return routes to preserve the client source IP in captures. The service address is deliberately duplicated on separate loopbacks. Either selected path can answer the same client request. The two WANs have no interconnect, uplink, default route or DNS forwarder. WSL's initial namespace serves only the unprivileged local management UI and API.

## Data traffic and monitoring traffic

- **Data traffic.** The client pings 192.0.2.80, queries DNS there and connects to the returned address. Only the router's selected default leads to this destination. Both peers serve an A record for `app.netpilot.test.` pointing to 192.0.2.80 on DNS port 1053. Each serves HTTP port 8080 with a static `/health.txt` body identifying its WAN. Use fresh connections and explicit DNS destination/port. Disable retries through external resolvers and HTTP proxies.
- **Path monitoring.** From np-router, send echo, DNS and HTTP probes directly to 10.77.1.2 and 10.77.2.2. Bind the corresponding router source address and verify the route lookup selects its expected interface. Each responder listens on its peer and service addresses. Validate the DNS answer and send the independent HTTP probe directly to the peer address. Following the DNS answer for the HTTP probe would exercise the selected default.
- **Guard against probe fallback.** Keep a covering unreachable route for each probe subnet (10.77.1.0/24 and 10.77.2.0/24) in np-router. The connected /30 wins while available. With the /30 missing, its /24 prevents fallback to the default. Report the missing connected path explicitly. Verify both destination lookups before and after a switch.
- **Route confirmation.** Replace one known default in the router, serialize writes and read back its next hop and interface. Check the lookup for a forwarded client packet to 192.0.2.80. Correlate a new client request with simultaneous captures on both router WAN ports. Background probes legitimately continue on the standby interface.

## Faults and reversal

| Scenario | Injection | Expected observation and reset |
| --- | --- | --- |
| Path outage | Apply 100% egress loss on one owned WAN peer interface | Replies on that path disappear for ICMP, DNS and HTTP. Remove the owned qdisc to restore them. |
| Sustained delay or loss | Apply 250 ms egress delay on one peer, or configurable partial loss | RTT increases by about one added egress delay, or the observed echo loss rises across rounds. Record observed samples for probabilistic loss. Remove the owned qdisc. |
| Service failure | Stop only the recorded DNS or HTTP responder on one peer | Other protocols continue on that peer. Restart the same service and verify its response. |
| Brief, repeated or dual fault | Apply and clear the preceding profiles at recorded round boundaries on one or both peers | Compare route and events with configured counters. Clear each owned profile and verify baseline on both paths. |

Use a fixed set of bounded profiles and a reserved qdisc handle. Inspect existing qdisc state before changing it and refuse unexpected configuration. The baseline is an unimpaired veth. Capture on named lab interfaces with bounded time and file size. Filter data evidence by client IP and shared destination. Record probe traffic separately by peer IP. Linux reference manuals describe the underlying operations. [Namespaces](https://man7.org/linux/man-pages/man8/ip-netns.8.html), [routes](https://man7.org/linux/man-pages/man8/ip-route.8.html), [netem](https://man7.org/linux/man-pages/man8/tc-netem.8.html).

## Ownership and lifecycle

1. Acquire a single lifecycle lock in a protected NetPilot runtime directory. Use an exact namespace and interface inventory. Abort before mutation on a same-name resource without matching ownership. Capture the initial namespace's route and interface inventory read-only.
2. Journal intended steps and record created namespace device/inode identities, veth peers, child PID and start time, and fault state in a privilege-owned manifest. Verify identities on re-entry. On a crash in an ambiguous creation window, stop and report the conflicting resource for operator inspection.
3. Limit named namespace handles and runtime files to the project inventory. Create links from within owned namespaces, enable forwarding only in np-router, and launch services with privileges dropped. A second setup verifies a ready lab under the lock. For interrupted setup, run ownership-checked cleanup before retrying.
4. On failure or teardown, stop owned workers and captures first, check for unexpected namespace users, and unwind verified resources in reverse order. Preserve the manifest on partial failure. A second cleanup with no owned resources succeeds. Never sweep by prefix, kill an unknown PID, flush a table or delete all namespaces.
5. Compare initial-namespace snapshots with baseline and report unexpected differences. No host bridge, NAT, default route change, host resolver edit, or Windows operation is required.

The optional Phase 4 connection adds one filesystem socket at `/run/netpilot-api-<operator UID>.sock`. The helper binds an unused path under the lab lifecycle lock and records its identity. Cleanup removes only that registered socket after matching its type, device and inode. The listener crosses namespaces by inherited descriptor. It adds no IP link, address or route. See the [IPC and storage design](ARCHITECTURE.md#data-and-controls).

### Dashboard fault scope

Opt-in simulation uses the same peer egress netem operations and ownership checks as the CLI. A shared manifest revision advances on each attempted fault write, including CLI changes. The helper checks the recorded qdisc handle and saved options on read-back. An unfinished fault journal blocks further dashboard changes. Restoring one WAN removes both impairments on that WAN. Reset all faults clears both peers sequentially under the lock and leaves the route to the controller. A partial failure requires inspection of both peers.
