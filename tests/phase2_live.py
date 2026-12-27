"""Opt-in Phase 2 WSL acceptance. Run as the operator after installing the monitor."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
from zipfile import ZipFile

from phase1_live import HELPER, RUNTIME, expect, lab, snapshot

ROOT = Path(__file__).resolve().parents[1]


class Observer:
    def __init__(self, proc):
        self.proc = proc
        self.number = 0

    def read(self):
        pipe = self.proc.stdout
        expect(select.select([pipe], [], [], 12)[0], "Observer failed to produce a bounded round")
        line = pipe.readline()
        expect(line, f"Observer closed output at round {self.number}")
        rec = json.loads(line)
        self.number += 1
        expect(rec["round"] == self.number and rec["euid"] == 65534, "Round or privilege mismatch")
        print("measurement", json.dumps(rec, separators=(",", ":")), flush=True)
        for name, w in rec["wans"].items():
            expect(w["interface"] == {"primary": "r-w1", "backup": "r-w2"}[name]
                   and w["route"]["status"] == "ok", "Incorrect source route")
        return rec

    def after(self, instant, predicate, description, attempts=5):
        for _ in range(attempts):
            rec = self.read()
            if datetime.fromisoformat(rec["started_at"]) >= instant and predicate(rec["wans"]):
                print("verified", description, "in round", self.number, flush=True)
                return rec["wans"]
        raise RuntimeError(f"Missing observation: {description}")


@contextmanager
def observer(rounds=None):
    argv = ["sudo", "--", HELPER, "monitor", "--interval", "2"]
    if rounds:
        argv += ["--rounds", str(rounds)]
    with tempfile.TemporaryFile() as err, subprocess.Popen(
            argv, stdout=subprocess.PIPE, stderr=err, bufsize=0) as proc:
        try:
            yield Observer(proc)
        finally:
            # Closing a consumer pipe stops a continuous observer on its next output.
            proc.stdout.close()
            try:
                rc = proc.wait(timeout=12)
            except subprocess.TimeoutExpired:
                proc.terminate()
                rc = proc.wait(timeout=6)
            err.seek(0)
            expect(rc == 0, f"Observer exited {rc}: {err.read().decode(errors='replace')}")


def now():
    return datetime.now(timezone.utc)


def healthy(w):
    return (w["state"] == "healthy" and w["icmp"]["sent"] == w["icmp"]["received"] == 5
            and w["icmp"]["mean_rtt_ms"] is not None and w["dns"]["rcode"] == "NOERROR"
            and w["dns"]["answers"] == ["192.0.2.80"] and w["http"]["code"] == 200
            and w["http"]["body"] == w["name"])


def run_trials():
    with observer(12) as o:
        for _ in range(12):
            expect(all(healthy(w) for w in o.read()["wans"].values()), "Expected two healthy paths")

    with observer() as o:
        expect(all(healthy(w) for w in o.read()["wans"].values()), "Initial round unhealthy")
        for active, standby in (("primary", "backup"), ("backup", "primary")):
            lab("select", active)
            lab("impair", standby, "--delay-ms", "250")
            o.after(now(), lambda w: healthy(w[active]) and w[standby]["state"] == "degraded"
                    and "icmp.latency_threshold" in w[standby]["reasons"], f"delay on standby {standby}")
            lab("restore", standby)
            o.after(now(), lambda w: all(healthy(p) for p in w.values()), "delay recovery")
            expect(lab("status")["active"] == active, "Monitor changed the selected route")

        lab("impair", "primary", "--loss-percent", "50")
        o.after(now(), lambda w: healthy(w["backup"]) and w["primary"]["state"] == "degraded"
                and 0 < w["primary"]["icmp"]["loss_percent"] < 100, "partial loss", attempts=8)
        lab("outage", "primary")
        o.after(now(), lambda w: healthy(w["backup"]) and w["primary"]["state"] == "down"
                and w["primary"]["icmp"]["received"] == 0 and w["primary"]["icmp"]["mean_rtt_ms"] is None
                and w["primary"]["icmp"]["loss_percent"] == 100, "complete outage")
        lab("restore", "primary")
        # The first round after the change may straddle restoration. Keep that transition as evidence.
        seen_recovery = False
        for _ in range(4):
            w = o.read()["wans"]["primary"]
            seen_recovery |= bool(w["transition"] and w["transition"]["to"] == "healthy")
            if healthy(w) and seen_recovery:
                break
        expect(healthy(w) and seen_recovery, "Continuous observer missed recovery")

        for service, other in (("dns", "http"), ("http", "dns")):
            lab("stop-service", "primary", service)
            o.after(now(), lambda w: w["primary"]["state"] == "degraded"
                    and w["primary"][service]["status"] in ("failed", "timeout")
                    and w["primary"][other]["status"] == "ok" and healthy(w["backup"]),
                    f"isolated {service} failure")
            lab("start")
            o.after(now(), lambda w: all(healthy(p) for p in w.values()), f"{service} recovery")

    expect(lab("status")["active"] == "backup", "Route changed after observation")
    expect(lab("check", "client")["http_body"] == "backup", "Client no longer uses backup")
    lab("reset")
    expect(lab("check", "client")["http_body"] == "primary", "Client baseline failed")


def main():
    expect(os.geteuid() != 0, "Run as the ordinary WSL operator")
    expect(Path(HELPER).read_bytes() == (ROOT / "lab/netpilot_lab.py").read_bytes(), "Refresh lab helper")
    with ZipFile(Path(HELPER).with_name("monitor.pyz")) as archive:
        for src in (ROOT / "backend/monitoring").glob("*.py"):
            expect(archive.read("monitoring/" + src.name) == src.read_bytes(), "Refresh monitor archive")
    print(now().isoformat(), os.uname().release, flush=True)
    expect(lab("status")["phase"] == "absent", "Test requires a clean start")
    before = snapshot()
    lab("setup")
    try:
        lab("start")
        run_trials()
    finally:
        lab("cleanup")
    lab("cleanup")
    expect(before == snapshot() and not RUNTIME.exists(), "Host inventory or runtime cleanup mismatch")
    print("PASS Phase 2 live acceptance: both paths, faults, transitions, manual routes and cleanup", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        sys.exit(f"Live acceptance incomplete: {exc}")
