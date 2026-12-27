# Independent NetPilot reproduction

**Pending.** A group member other than the original operator must perform this from a clean lab using the [installation guide](INSTALL.md) and [demo runbook](DEMO.md). Keep the completed worksheet, operator identity, evidence index and contribution records outside the public source tree. This is an empty worksheet. Earlier Phase 6 evidence, automated checks and an author's rehearsal cannot sign it off. Use a dedicated installation with its own ordinary account and private data. Never remove another run to make the history look empty.

## Quick checklist

Use a private copy of this worksheet. Leave unchecked items pending and describe any blockers. The installation and reproduction are separate results.

- [ ] **Fresh installation.** On a new Windows 11 / Ubuntu 24.04 WSL 2 setup, complete [installation steps 1–5](INSTALL.md). Record the Git revision or archive SHA-256, prerequisites, dependency checks, installer outcome and any help needed. Reusing an installed helper does not verify fresh installation.
- [ ] **Before startup.** Open two Ubuntu tabs, **Evidence** and **Launcher**. Confirm an absent lab and save the initial inventory below.
- [ ] **Independent run.** Start from Launcher. Follow the full [rehearsal](DEMO.md#rehearsal-sequence), including client traffic and captures. Complete the observation table as you go.
- [ ] **Shutdown.** Restore normal conditions and stop from Launcher. Verify the final inventory in Evidence. Keep the run files private.

## Before the run

Keep the **Evidence** tab open until the final comparison. Use a neutral run label. Record Windows build, browser, PowerShell `wsl --list --verbose` result, timezone, start UTC, kernel, Python, Node and npm versions. If using nvm, load it in both tabs as described in [step 2](INSTALL.md#2-install-ubuntu-tools). Never include passwords, tokens or identifying screenshots in shared notes.

In **Evidence**, run the whole block. It creates a new private folder and defines two functions for this terminal. The inventory covers WSL namespace names, stable link attributes and IPv4/IPv6 routes in all tables. It also checks for lab handles, runtime state, the operator socket and listeners on the demo ports. It does not measure Windows network settings.

```bash
cd ~/projects/NetPilot
umask 077
mkdir -p var
evidence=$(mktemp -d "$PWD/var/reproduction-XXXXXXXX")
lab=/usr/local/lib/netpilot/netpilot-lab

netpilot_inventory() (
    set -euo pipefail
    ip netns list | LC_ALL=C sort
    listeners=$(ss -H -ltn '( sport = :8000 or sport = :5173 )')
    test -z "$listeners" || { echo "Demo port in use" >&2; exit 1; }
    .venv/bin/python - <<'PYTHON'
import os
from lab.netpilot_lab import HANDLES, NAMES, RUN, host_snapshot
paths = [RUN, f"/run/netpilot-api-{os.getuid()}.sock", *(HANDLES / name for name in NAMES)]
if any(os.path.lexists(path) for path in paths):
    raise SystemExit("Existing NetPilot resources. Stop and inspect.")
print("WSL host SHA-256", host_snapshot())
PYTHON
)

netpilot_record() (
    set -euo pipefail
    set -C
    test -d "$evidence"
    sudo -- "$lab" status > "$evidence/$1-status.json"
    grep -Fx '{"phase": "absent"}' "$evidence/$1-status.json"
    netpilot_inventory > "$evidence/$1.txt"
    cat "$evidence/$1.txt"
    echo "Saved $1 in $evidence"
)

(
    set -eu
    test -d "$evidence"
    if [ -e .git ]; then
        git diff --quiet HEAD --
        git ls-files --others --exclude-standard > "$evidence/untracked.txt"
        test ! -s "$evidence/untracked.txt"
        git rev-parse --verify HEAD > "$evidence/package.txt"
    else
        sha256sum --strict --quiet -c SHA256SUMS
        sha256sum "$HOME/netpilot-incoming/NetPilot-7B.tar.gz" > "$evidence/package.txt"
    fi
    date -u > "$evidence/start.txt"
    ./netpilot check > "$evidence/readiness.txt"
    netpilot_record before
)
```

Require **absent**, a 64-digit fingerprint and **Saved before**. Check `package.txt` against the intended Git revision or the trusted archive hash, as appropriate. Stop if a command fails, another lab is running or the kit is different. Preserve partial files. Use a new evidence directory for a new attempt.

In **Launcher** run the following, keeping the foreground process open.

```bash
cd ~/projects/NetPilot && ./netpilot start
```

Record the printed session directory. Follow [start and unlock](DEMO.md#start-and-unlock) from step 2. Record the session, applied settings, revision and timezone. Use a private third tab only for the token. Type `capture` in Launcher at each healthy checkpoint. Before **Complete primary outage** return here to start the client observer.

## Observe client traffic

In the evidence terminal, immediately **before** an outage with a healthy selected route, run the block below. Start the fault after at least two successful requests. The installed observer in np-client issues roughly one fresh HTTP request per second with a bounded timeout. The pipeline keeps 100 records (about 100 s), then the worker exits on the closed pipe. Wait for it to finish before cleanup. Use a new file if repeating. Discard incomplete windows as proof of timing and record why.

```bash
(
    set -euo pipefail
    test -d "$evidence"
    samples=$(mktemp "$evidence/client-XXXXXXXX.jsonl")
    sudo -- "$lab" client-watch | head -n 100 | tee "$samples"
    test "$(wc -l < "$samples")" -eq 100
    echo "Saved 100 observations in $samples"
)
```

Use the launcher's `capture` command before injection, once backup is established and after return. It performs a separate client transaction with simultaneous bounded tcpdump on both WAN ports. Each successful record includes counts and packet examples. These are spot checks, not a continuous packet trace across the switch. Keep the client stream running across failure and restoration. If the demonstration needs longer, start a fresh window before restoration.

## Observation index

Mark each item only after seeing it. For each row record the UTC time, session and round, event IDs, evidence file and line or packet example number, observed outcome and any discrepancy. Preserve the originals in ignored local storage. Annotate copies using the time, interface, direction, source/destination addresses and TCP ports. Never submit tokens, database files or raw traffic to Git.

| Done | Observation to reproduce | Evidence to cross-check |
| --- | --- | --- |
| [ ] | Healthy baseline and both independent probes | Applied policy, zero hold, qualified standby, healthy protocol results, primary capture and HTTP body |
| [ ] | Latency and partial loss | Requested versus confirmed profile, measured round RTT and loss, unaffected standby and removal |
| [ ] | Primary outage | Submission and confirmation times, first affected round, consecutive down observations, failed new client requests |
| [ ] | Automatic failover | Decision reason, verified route and lookup, failover event, first successful new backup request, matching paired capture |
| [ ] | Recovery and automatic return | Restore confirmation, first healthy round, eligibility and hold, verified primary, client responses and capture |
| [ ] | Requested return | Automatic return disabled, healthy backup retained, eligible request ID, confirmed result, verified primary and capture |
| [ ] | Both unavailable | Overlap of both down states, retained route, failed client requests, primary then backup recovery |
| [ ] | Dashboard and history | Expanded monitoring status, lab controls, one banner and recent event per confirmed switch, grouped decisions and individual IDs, inspected points and matching markers |
| [ ] | Report query | Record local and UTC bounds, counts, missing observations, both CSV row totals and saved PDF inspection |
| [ ] | Restore and exit | Zero faults, original settings applied, primary verified, operator locked, observers finished, launcher stopped |
| [ ] | Cleanup | Absent status, no lab runtime or operator socket, matching before/after inventory, both loopback servers stopped |

### Timing notes

The launcher saves `controller.jsonl` and successful `captures.jsonl` entries in the named run folder. Use Events → Technical JSON for operator ID, request and result times. Use controller `completed_mono` for first affected and recovered round completions and `verified_mono` for verified switches. Client `start` and `end` use the same WSL monotonic clock. Match the first successful request **started after** verification to the expected WAN. Count successes and failures, and bound interruption with the last successful completion before the failures and first successful completion after them. Record the sample interval.

The browser queues actions. Its request and result timestamps are UTC labels, not kernel injection times. Use a stopwatch from operator confirmation to displayed changes for approximate audience-visible timing. Label that method and its uncertainty. Never subtract a monotonic value from a wall timestamp. If a boundary, packet or request is missing, mark that claim unverified. Use [Phase 6 results](PHASE6_RESULTS.md) separately for measured acknowledgement-to-switch timings.

## After shutdown

Follow [restore and stop](DEMO.md#restore-and-stop) in Launcher. Wait for **Lab absent** and **API and dashboard stopped**. In the original **Evidence** tab run the whole block. Do not rerun the initial block to replace a missing baseline.

```bash
(
    set -eu
    test -s "$evidence/before.txt"
    netpilot_record after
    diff -u "$evidence/before.txt" "$evidence/after.txt"
    date -u > "$evidence/end.txt"
    echo "Matched WSL inventories and absent lab"
)
```

Require **Saved after**, no differences and **Matched WSL inventories and absent lab**. An error or missing output leaves cleanup verification pending. Preserve discrepancies and follow [recovery](DEMO.md#troubleshooting-and-recovery). Never change host routes to make the comparison pass.

Keep both status files and inventories, package hash, readiness output, versions, times and witness logs with the run's controller trace and captures. Record the paths to privately saved screenshots, CSVs and PDF, without copying the entire demo directory. It contains the operator token. Document deviations and unresolved limitations. Record actual contributions and dated operator sign-off only in the private submission. An incomplete run remains pending.
