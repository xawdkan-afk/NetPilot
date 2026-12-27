"""Operator-run Phase 3 acceptance using the real monitor, kernel routes, packets and client."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import select
import subprocess
import tempfile
import threading
import time
from zipfile import ZipFile

from phase1_live import HELPER, RUNTIME, command, expect, lab, snapshot


def output(label, data):
    print(label, json.dumps(data, separators=(",", ":")), flush=True)


class Events:
    def __init__(self, proc):
        self.proc = proc
        self.switches = []

    def until(self, predicate, seconds=45):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            pipe = self.proc.stdout
            expect(select.select([pipe], [], [], max(0, end - time.monotonic()))[0], "Controller event timed out")
            line = pipe.readline()
            expect(line, "Controller closed output")
            e = json.loads(line)
            output("event", e)
            expect(e["outcome"] not in ("failed", "uncertain", "unavailable", "conflict"),
                   f"Unexpected actuator outcome: {e}")
            if e["outcome"] in ("verified", "reconciled"):
                self.switches.append(e)
                expect(e["lookup"]["gateway"] == {"primary":"10.77.1.2","backup":"10.77.2.2"}[e["new_route"]],
                       "Forwarding lookup mismatch")
            if predicate(e):
                return e
        raise RuntimeError("Required decision was not observed")


@contextmanager
def controller(*args):
    with tempfile.TemporaryFile() as err, subprocess.Popen(["sudo", "--", HELPER, "controller", *args],
            stdout=subprocess.PIPE, stderr=err, bufsize=0) as proc:
        events = Events(proc)
        try:
            events.until(lambda e: e["event"] == "startup" and e["euid"] == 65534, 12)
            yield events
        finally:
            if proc.poll() is None:
                lab("stop-controller")
            rc = proc.wait(timeout=12)
            err.seek(0)
            expect(rc == 0, f"Controller exited {rc}: {err.read().decode(errors='replace')}")


@contextmanager
def witness():
    samples = []
    stop = threading.Event()
    with subprocess.Popen(["sudo", "--", HELPER, "client-watch"], stdout=subprocess.PIPE, bufsize=0) as proc:
        def collect():
            try:
                for line in proc.stdout:
                    r = json.loads(line)
                    samples.append(r)
                    output("client_http", r)
                    if stop.is_set():
                        break
            finally:
                proc.stdout.close()
        thread = threading.Thread(target=collect, daemon=True)
        thread.start()
        try:
            yield samples
        finally:
            stop.set()
            thread.join(timeout=4)
            expect(proc.wait(timeout=5) == 0, "Client witness failed to stop")


def timed(*args):
    begin = time.monotonic()
    lab(*args)
    done = time.monotonic()
    output("operator_time", dict(command=list(args), begin=begin, acknowledged=done))
    return done


def confirm(events, samples, begin, target, reason, limit=45):
    e = events.until(lambda x: x["outcome"] in ("verified", "reconciled"), limit)
    expect(e["new_route"] == target and e["reason"] == reason, "Wrong routing decision")
    expect(e["hold_remaining_s"] == 0, "Switch inside hold-down")
    if reason == "active_unhealthy":
        expect(e["unhealthy_streak"][e["previous_route"]] == 3 and e["healthy_streak"][target] >= 3,
               "Failover did not occur on the third eligible unhealthy round")
    else:
        expect(e["healthy_streak"]["primary"] >= 6, "Premature failback")
    cap = lab("capture")
    expect(cap["active"] == target and cap["client_result"]["http_body"] == target, "Client/capture mismatch")
    # This independently sampled client stream spans the fault and switch.
    stamp = e["verified_mono"]
    end = time.monotonic() + 4
    while time.monotonic() < end and not any(r["ok"] and r["wan"] == target and r["start"] >= stamp for r in samples):
        time.sleep(.05)
    first = next(r for r in samples if r["ok"] and r["wan"] == target and r["start"] >= stamp)
    baseline = [r for r in samples if r["ok"] and r["end"] <= begin]
    expect(baseline, "No successful pre-injection client observation")
    last_ok = baseline[-1]["end"]
    failed = 0
    gap = worst = 0
    for r in list(samples):
        if not baseline[-1]["end"] < r["end"] <= first["end"]:
            continue
        if not r["ok"]:
            failed += 1
            gap += 1
        else:
            if gap:
                worst = max(worst, r["end"] - last_ok)
            last_ok, gap = r["end"], 0
    evidence = dict(target=target, reason=reason, round=e["round"], route_s=round(stamp-begin, 3),
                    first_verified_client_s=round(first["end"]-begin, 3), failed_client_requests=failed,
                    max_success_gap_with_failure_s=round(worst, 3))
    output("timing", evidence)
    return evidence


def both_healthy(e):
    return e["event"] == "decision" and all(v == "healthy" for v in e["states"].values())


def default_trials(samples):
    with controller() as events:
        duplicate = command("sudo", "--", HELPER, "controller", "--rounds", "1", success=False)
        expect(duplicate.returncode and "already owns" in duplicate.stderr, "Conflicting controller was admitted")
        events.until(lambda e: both_healthy(e) and min(e["healthy_streak"].values()) >= 6
                     and e["hold_remaining_s"] == 0)
        lab("capture")
        # Restore immediately after exactly two completed bad rounds.
        for _ in range(2):
            lab("impair", "primary", "--delay-ms", "250")
            events.until(lambda e: e.get("unhealthy_streak", {}).get("primary") == 2)
            lab("restore", "primary")
            events.until(both_healthy)
        expect(not events.switches, "Short faults caused a switch")

        lab("impair", "primary", "--loss-percent", "50")
        events.until(lambda e: e["states"]["primary"] in ("degraded", "down"))
        lab("restore", "primary")
        events.until(both_healthy)
        outage = timed("outage", "primary")
        timing = confirm(events, samples, outage, "backup", "active_unhealthy")
        expect(0 <= timing["route_s"] <= 20, "Default outage failover exceeded 20 seconds")
        restored = timed("restore", "primary")
        confirm(events, samples, restored, "primary", "primary_recovered", limit=55)
        expect(len(events.switches) == 2, "Unexpected number of route transitions")
        lab("outage", "primary")
        lab("outage", "backup")
        events.until(lambda e: e["reason"] == "neither_path_healthy" and set(e["states"].values()) == {"down"}
                     and min(e["unhealthy_streak"].values()) >= 3)
        lab("restore", "primary")
        lab("restore", "backup")
        events.until(both_healthy)
        expect(len(events.switches) == 2 and lab("status")["active"] == "primary", "Dual outage changed the route")


def disabled_trials(samples):
    with controller("--interval", "2", "--timeout", "1", "--hold-down", "8", "--no-auto-failback") as events:
        events.until(lambda e: both_healthy(e) and e["hold_remaining_s"] == 0)
        lab("capture")
        impaired = timed("impair", "primary", "--delay-ms", "250")
        confirm(events, samples, impaired, "backup", "active_unhealthy")
        lab("request-failback")
        events.until(lambda e: e.get("operator_request") and e["reason"] == "request_ineligible")
        timed("restore", "primary")
        events.until(lambda e: both_healthy(e) and e["healthy_streak"]["primary"] >= 12)
        expect(len(events.switches) == 1 and lab("status")["active"] == "backup", "Disabled failback switched")
        requested = timed("request-failback")
        confirm(events, samples, requested, "primary", "requested_failback")
        expect(len(events.switches) == 2, "Unexpected additional selection")
        lab("select", "backup")
        events.until(lambda e: e["reason"] == "route_resynchronized" and e["new_route"] == "backup")
        expect(lab("status")["active"] == "backup", "External selection overwritten")


def main():
    expect(os.geteuid() != 0, "Run as the WSL operator")
    root = Path(__file__).resolve().parents[1]
    expect(Path(HELPER).read_bytes() == (root/"lab/netpilot_lab.py").read_bytes(), "Refresh helper")
    with ZipFile(Path(HELPER).with_name("controller.pyz")) as archive:
        for package in ("monitoring", "controller"):
            for src in (root/"backend"/package).glob("*.py"):
                expect(archive.read(package+"/"+src.name) == src.read_bytes(), "Refresh controller archive")
    print(datetime.now(timezone.utc).isoformat(), os.uname().release, flush=True)
    expect(lab("status")["phase"] == "absent", "Clean lab required")
    before = snapshot()
    lab("setup")
    try:
        lab("start")
        with witness() as samples:
            default_trials(samples)
            disabled_trials(samples)
        lab("reset")
        expect(lab("check", "client")["http_body"] == "primary", "Client baseline failed")
    finally:
        lab("cleanup")
    lab("cleanup")
    expect(before == snapshot() and not RUNTIME.exists(), "Host or cleanup inventory mismatch")
    print("PASS Phase 3 live acceptance: thresholds, verified routes, client traffic, captures and cleanup")


if __name__ == "__main__":
    main()
