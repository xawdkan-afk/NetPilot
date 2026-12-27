# NetPilot live demonstration

Allow **10–15 minutes** for the full rehearsal after [installation](INSTALL.md). One operator uses one Ubuntu foreground terminal, one private terminal for the token and a Windows browser. Keep the computer awake. Close old dashboard tabs. Start with no NetPilot lab, no other operator and free local ports 8000 and 5173. Keep Windows and WSL host networking unchanged.

## Start and unlock

1. In Ubuntu run the following. Enter your Linux password only at the normal sudo prompt. The launcher serves the local build, asks the installed helper to create a fresh lab, starts both service pairs and runs the controller with `--api --simulation`. Leave this terminal open.

   ```bash
   cd ~/projects/NetPilot && ./netpilot start
   ```

2. Wait for **Open** after the first fresh two-WAN round from this controller. Open [http://127.0.0.1:5173/](http://127.0.0.1:5173/) in Windows. Expect **Online**, **Laboratory Connected**, **Controller Running** and **Active route Primary WAN**. Type `status` and Enter in the launcher to compare session, round, storage, health and route. A separate Ubuntu terminal can also run `./netpilot status` from the project root.
3. Before projecting, use a **private** Ubuntu tab. Run `cat ~/projects/NetPilot/var/demo/operator.token`, copy only the token and close the private tab. On **Overview → Simulation Lab** or **Policy**, paste it into **Operator token** and click **Unlock**. Clear the clipboard and decline password saving. Keep credentials out of logs, screenshots, shared clipboards and recordings. Unlock applies to the current page session. **Lock** or reload clears access.
4. Inspect **Policy**. The demo database persists between runs separately from `var/api`. Record the previous settings and revision. Use the [defaults below](#policy-reference) for these timings. If necessary, agree to restore defaults, select **Restore defaults → Save policy**, confirm and wait for **Controller applied**. Preserve any pre-existing custom values for restoration at the end.

## Rehearsal sequence

Use observed state to advance. Allow a round or two for each action. Confirm only the intended WAN and values. A requested action can still fail. Wait for confirmation and the applied profile, then for **subsequent** probe rounds. The confirming round can contain pre-change measurements.

### 1. Baseline and presentation

- Wait about 30–40 seconds from startup or a policy change. Both WANs should be **Healthy** with ICMP, DNS and HTTP **ok**, low measured RTT and normally 0% loss. Expect active failures 0/3, backup qualified 3/3, primary recovery 6/6 and hold-down 0 s. The display caps counters at their goals. Missing progress just after a switch can last one evaluation.
- Choose **Verify route**, confirm and inspect the outcome. Type `capture` in the launcher while the selected WAN is healthy. Expect two echoes, DNS A 192.0.2.80, HTTP 200 with body `primary`, packets in both directions on primary and zero matching packets on backup. Save the session folder printed at startup. Capture briefly holds the lab lock, so avoid doing this during a switch.
- Select a device to show its addresses, interfaces or last observations. Use **Close details** or Escape. **Expand topology** shows each WAN’s round-trip time (RTT), packet loss, qualification and recent switches over 24 hours. Check **Live monitoring** beside the logo. **Starting**, **Stale** or **Offline** means you should wait or investigate before describing current performance. Missing readings appear as dashes. **Fullscreen** and **Exit fullscreen** depend on browser support. **Simulation Lab** opens controls in either view. Use **Close topology** to return. A solid line marks selection, dashed marks standby, red marks down. Motion indicates passing protocol checks on the active path. It cannot prove delivery.

### 2. Latency and packet loss

1. In **Policy** temporarily clear **Count degraded rounds as unhealthy**, save, confirm and wait for application. Down still counts. This keeps demonstrable degradation from triggering routine switches. Only healthy rounds count toward eligibility or recovery.
2. Open **Simulation Lab → Primary**. Choose **High latency → Apply settings** and confirm 250 ms / 0%. Wait 5–15 seconds. Expect roughly one extra 250 ms in primary RTT, **Degraded** and an unaffected backup. Show the **Latency** chart. **Remove delay**, confirm and wait for healthy samples.
3. Choose **Packet loss → Apply settings**, confirm 0 ms / 40% and inspect **Packet loss** over 3–5 rounds (about 15–25 seconds). Five echoes give loss in steps of 20 percentage points. Random outcomes can include 0% or 100%. DNS and HTTP can fail independently. **Remove loss**, confirm and verify recovery.
4. Re-enable **Count degraded rounds as unhealthy**, save and wait for **Controller applied**, both healthy, backup qualified and hold-down zero. Allow another 30–40 seconds. If the route changed, wait for primary recovery and verified return before continuing.

### 3. Complete primary outage and automatic return

1. Confirm automatic failback is on. For a timed reproduction, start the [independent client observation](REPRODUCTION.md#observe-client-traffic) now. Select **Primary → Outage** and confirm. This applies 100% reply loss. Expect **Down**, measured 100% loss when all five echoes went unanswered, unavailable RTT and failed probes. The backup continues to be measured.
2. Watch **Active failures**. On the third consecutive unhealthy round with eligible backup and expired hold-down, expect an automatic switch to **Backup WAN**. Allow roughly 15–20 seconds after the applied outage. Stay on Overview. Check that **Failover confirmed** shows the route, reason and local time, and **Recent events** shows one matching change without refreshing. Expect renewed hold-down and the changed path. Type `capture` again. Require HTTP 200 with body `backup`, positive backup count and zero primary count.
3. Select **Primary** even though backup is active. Choose **Restore** and confirm. Expect a healthy primary on later rounds. Let six consecutive healthy rounds and the hold-down complete, typically 30–40 seconds. Check **Failback confirmed**, active primary and a new hold-down. A banner closes after ten seconds or with **Dismiss route notification**. Switching pages or reconnecting should not announce old records again. The banner confirms the route change. Use the client check to verify connectivity. Repeat `capture` and check primary delivery.

[Phase 6](PHASE6_RESULTS.md) measured means of 15.828 s to verified failover, 16.512 s to the first sampled successful request after failover and 31.933 s to automatic return. Those trials used acknowledged terminal injections. Browser queueing adds time. Existing TCP connections may break. Record the current run's observations independently.

### 4. Requested return

Turn **Automatic failback** off in Simulation Lab and confirm the save. Wait for **Applied**, qualification and zero hold-down. Repeat the primary outage, wait for verified backup and restore **Primary**. Leave both healthy for at least six rounds and until the hold-down expires. The healthy backup remains selected. Read the block reason until **Eligible for recheck** appears. Choose **Request failback** once, confirm and wait for the next decision (usually 5–10 seconds). Verify the operator result, failback event, primary route and client capture. Re-enable automatic failback, confirm and wait for application. Emergency switching remains enabled throughout.

### 5. Both WANs down

With primary active and both healthy, apply **Backup → Outage** first. Wait for backup **Down**, then apply **Primary → Outage**. These are separate operations with overlapping effects. Observe at least three full rounds with both down (about 15–20 seconds). Expect both WAN links red, no healthy destination, no switch and no client reachability. A retained kernel route is possible even with both paths unusable. Management stays available outside the lab. Check the controller trace for `neither_path_healthy`. Restore **Primary** first, verify healthy client delivery, then restore **Backup**. Wait for both healthy and qualified. A misplaced fault can be cleared with **Reset all faults**.

### 6. History, reports and exports

- **Overview** shows five minutes of **Latency** or **Packet loss**, current readings and recent events. The panel links open **Monitoring** and **Events**. The wordmark returns home. On narrow screens use the navigation menu. The sun/moon button persists the theme. **Refresh** fetches status. **Retry** repeats a failed read.
- **Monitoring** compares latency, loss and health with route markers. Cyan is primary, purple is backup. Close switches share a count label. Each marker retains its time. Hover the label for the individual times or check **Events**. Hover or tap a point, or focus a chart and use arrow keys and Enter. Inspect a round's protocol results, then **Follow latest**. Escape dismisses the tooltip. Distinguish missing RTT, actual zero and a collection gap. **Unknown** means insufficient reliable evidence and blocks a switch.
- **Time range** offers 5 or 15 minutes, an hour, 6 or 24 hours. For the whole demo choose **Custom → From / Until → Apply** in the displayed local timezone. Use an increasing range of at most 31 days. Include the start and leave the end beyond the last event because it is exclusive.
- **Events** lists newest insertions first. Filter **Type** for health, failover, failback, operator requests and results, configuration, decisions or errors. Expand a row for facts and **Technical JSON** for event ID, timestamps and available details. Repeated consecutive decisions show a count and first and last times. Expand the group, then a decision, then **Technical JSON**. Enter or Space toggles the focused summary. Counts cover the current page of records. A run may continue on the next page. Use **Older / Newer** to page. **Events CSV** here respects the current filter.
- **Reports** uses a fixed window. Reapply the period to update it. Check sample and event totals, coverage, measured RTT range, loss, missing values and switches. Download **Measurements CSV** and **Events CSV** for that same window. A second click during generation cancels. Open both files and compare rows excluding headers against the report. Choose **Print / Save PDF** and **Save as PDF**. In **More settings**, use **A4**, **Portrait**, default margins and 100% scale. Turn off **Headers and footers** to omit the browser title, URL, date and page numbers. Enable **Background graphics** for shaded sections. Check the preview and the saved file for a summary followed by a fresh page of charts. Check the last coverage paragraph and both axes for clipping. Browser settings and fonts can affect pagination. Store exports privately. Reports count observations, with no continuous uptime estimate. Dense charts may omit individual points.

## Simulation controls

**Primary / Backup** selects the impairment target independently of the active route and discards its unsent draft when switched. **Delay (ms)** and **Loss (%)** sliders and number fields edit whole values 0–2000 and 0–100. **Preset** stages High latency (250/0), Packet loss (0/40), Unstable connection (150/20), Complete outage (0/100) or Restore normal (0/0). **Apply settings** submits both values after confirmation. **Remove delay** or **Remove loss** keeps the other applied value. **Outage** and **Restore** directly propose 0/100 and 0/0. **Reset all faults** clears both WANs sequentially and leaves routing to the controller. Verify both profiles, particularly after an error.

**Verify route** requests a kernel read-back. **Request failback** asks for an eligible return, never a forced route. **Automatic failback** saves that policy flag directly on confirmation. **Check result** looks up an outstanding operation. If uncertain, inspect Events and applied values before another request.

## Policy reference

| Control | Default | What it changes |
| --- | --- | --- |
| Monitoring interval | 5 s | Time between scheduled round starts. Missed ticks are skipped. |
| Probe timeout | 2 s | Per-protocol limit. The shared round deadline allows two extra seconds. |
| Latency threshold / Packet loss threshold | 150 ms / 20% | Either measured value at or above threshold degrades a path. Partial service failures can also degrade it. |
| Failure rounds | 3 | Consecutive unhealthy evaluations of the selected path. |
| Alternate eligibility | 3 | Consecutive healthy evaluations required of the standby for emergency failover. |
| Primary recovery | 6 | Consecutive healthy evaluations for elective return. |
| Hold-down | 30 s | Minimum guard after startup, change of route or failed write. Settings changes restart qualification and preserve a longer existing guard. |
| Automatically return to recovered primary | On | Allows elective failback without a request. |
| Count degraded rounds as unhealthy | On | Counts degraded and down toward failure. Turning it off counts only down. |

**Cancel** reloads saved values. **Restore defaults** stages edits. **Save policy** validates, asks for confirmation and stores a revision. Wait for **Controller applied**. After a conflicting revision, cancel and review before editing again. Avoid changing thresholds during an outage demonstration.

## What the network is doing

| Component | Role in this demonstration |
| --- | --- |
| np-client and c-lan ↔ r-lan | The client at 10.77.0.2 sends real traffic via router 10.77.0.1. Each veth pair acts as a cable between isolated Linux network stacks. |
| np-router | The only forwarding namespace. Its default selects primary via 10.77.1.2 or backup via 10.77.2.2. Return routes preserve client identity. |
| np-wan1 and np-wan2 | r-w1 ↔ w1-edge and r-w2 ↔ w2-edge lead to separate peers. Each owns 192.0.2.80 on its own loopback. Neither has Internet access. |
| ICMP, DNS and HTTP | Echo replies give round-trip time and loss. Each DNS responder on port 1053 maps app.netpilot.test to 192.0.2.80. HTTP on port 8080 returns the WAN name at /health.txt. |
| Monitor and controller | Source-bound probes address each peer directly. Route checks and unreachable covering routes prevent silent fallback. Policy counts consecutive rounds and asks the scoped actuator to change and verify only the owned router default. |
| tc netem and tcpdump | The peer queue delays or drops replies. A bounded capture checks the client's new HTTP flow on both router WAN interfaces. Background monitor probes use other addresses. |
| Local management | The ordinary API receives controller frames over a private Unix socket, stores SQLite history and streams updates through the loopback dashboard proxy. The browser cannot run shell commands or start a lab. |

## Short verification after dashboard changes

Allow about five minutes on an installed system. With the lab stopped, run one workflow in the Ubuntu foreground terminal.

```bash
cd ~/projects/NetPilot && (cd frontend && npm run build) && ./netpilot start
```

1. Follow [start and unlock](#start-and-unlock) from step 2. Check [baseline and presentation](#1-baseline-and-presentation) and compare live readings with Overview.
2. Run [primary outage and automatic return](#3-complete-primary-outage-and-automatic-return) once. Stay on Overview through failover, expand the topology during recovery and watch for the failback banner. Check each switch against the retained events and the launcher's `capture` result. After the return, reload once and verify that neither banner repeats. Unlock privately again.
3. Follow [both WANs down](#5-both-wans-down). Expand the repeated decisions and verify individual rounds. After recovery, use [history and exports](#6-history-reports-and-exports) to compare the switch times, raw CSV rows and A4 preview.
4. Follow [restore and stop](#restore-and-stop) even if a check fails. Keep this verification separate from the independent reproduction.

## Restore and stop

1. Clear any remaining profiles, verify both at 0/0, wait for healthy rounds and primary delivery, and restore the recorded policy. Check **Controller applied** and resolve pending actions. Lock the panel, finish downloads and close the dashboard tab.
2. Let any independent client observation finish. In the **original launcher terminal**, type `stop` and press Enter. Ctrl+C also requests shutdown. Stay for a renewed sudo prompt if needed. The helper stops the registered controller, verifies namespace identities and performs guarded cleanup. The launcher reaps its own dashboard and API.
3. Require **Lab absent** and **API and dashboard stopped**. The helper checks host links and IPv4/IPv6 routing inventories against setup. Retain the private `var/demo/run-*/` traces. The demo database, saved settings, token and installed helper persist. Closing the browser alone leaves the system running.

## Troubleshooting and recovery

- **No dashboard** — Check the launcher output, `./netpilot status` and `ss -ltnp`. A refused connection after shutdown is expected. Resolve a port conflict through its owner. If WSL responds but Windows cannot open the page, check [WSL localhost access](https://learn.microsoft.com/en-us/windows/wsl/networking#accessing-linux-networking-apps-from-windows-localhost). Keep both servers on loopback. Never expose the app with a wildcard bind or port forwarding.
- **Offline controller, stale data or disabled controls** — Backend Online alone only confirms the API. Check the terminal, current session, storage, sample age, applied revision, unlock state, pending request and hold-down. Use the demo token from the same installation. The standalone API uses a different directory. Wait for fresh observations. A missing result or failed write needs investigation before another action.
- **Primary did not switch** — Check the actual streaks, alternate health, eligibility, remaining hold, applied policy and Events. Random loss need not sustain failure. A policy change restarts counting. Never force a route to complete the demonstration.
- **Interrupted shutdown or refused cleanup** — Save the exact error and session folder. First use the read-only checks below in Ubuntu. If ownership is uncertain, stop. Never delete handles, socket files, journals or interfaces manually.

```bash
lab=/usr/local/lib/netpilot/netpilot-lab
ip netns list
sudo -- "$lab" status
```

If a lab remains, inspect [the recovery procedure](LAB_RUNBOOK.md#stop-and-clean-up). Only for your positively identified session, with no other operator, use `sudo -- "$lab" stop-controller` if that controller is still running. Wait for its exit and for other known observers to end. Then run `sudo -- "$lab" cleanup && sudo -- "$lab" status`. Expect `{"phase": "absent"}`. A conflict or host mismatch is a failed check. Preserve diagnostics and investigate before retrying. Do not kill processes by name or change host routes to match a snapshot.
