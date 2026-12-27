"""Opt-in Phase 6 WSL validation. Run via tests/run_phase6_live.sh only."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import signal
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from time import monotonic as now
from zipfile import ZipFile

from phase1_live import HELPER, command, expect, lab, snapshot
from phase4_live import api, get, request, until
from phase5d_browser import cleanup_trial, finalize, stop_controller
from phase6_evidence import (PATHS, SOAK, SWITCH, audit, continuity, event_row, forwarding,
                             lookup, render, soak_checks, stats, utc)
from lab.netpilot_lab import living

PRIMARY, BACKUP = PATHS
HEALTHY = dict.fromkeys(PATHS, "healthy")


def wait_for(check, seconds, failure):
    end = now()+seconds
    while now() < end:
        value = check()
        if value:
            return value
        time.sleep(.1)
    raise RuntimeError(failure)


@contextmanager
def witness(folder):
    """Drain the ordinary np-client worker. Closing the pipe asks it to exit."""
    rows = []
    stop = threading.Event()
    proc = subprocess.Popen(["sudo", "-n", "--", HELPER, "client-watch", "--soak"],
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, process_group=0)

    def drain():
        with proc.stdout, (folder/"client.jsonl").open("xb") as out:
            for line in proc.stdout:
                out.write(line)
                out.flush()
                rows.append(json.loads(line))
                if stop.is_set():
                    break

    def finish():
        stop.set()
        thread.join(timeout=5)
        expect(proc.wait(timeout=6) == 0 and not thread.is_alive(), "Witness shutdown failed")

    thread = threading.Thread(target=drain, daemon=True)
    thread.start()
    with finalize("HTTP witness", finish):
        wait_for(lambda: rows and rows[-1]["ok"], 6, "No client baseline")
        yield rows


class Trial:
    def __init__(self, folder, client, db, samples, summary):
        self.folder, self.c, self.db, self.samples, self.summary = folder, client, db, samples, summary
        self.traces, self.linked = [], []
        self.route = PRIMARY
        self.refresh = now()
        self.deadline = now()+3300
        self.last = None

    def log(self, label, **data):
        entry = dict(utc=utc(), mono=now(), label=label, **data)
        with (self.folder/"timeline.jsonl").open("a") as out:
            print(json.dumps(entry), file=out)
        print(entry["utc"], label, flush=True)

    def operate(self, *args):
        begin = now()
        result = lab(*args)
        ack = now()
        self.log(" ".join(args), begin=begin, acknowledged=ack, result=result)
        return ack, result

    def capture(self, wan):
        _, result = self.operate("capture")
        return forwarding(result, wan)

    def client_after(self, stamp, wan):
        return wait_for(lambda: next((r for r in self.samples if r["start"] >= stamp and
                                      r["ok"] and r["wan"] == wan), None), 5, "No verified client HTTP")

    def next_frame(self):
        expect(now() < self.deadline, "Trial deadline")
        if now()-self.refresh >= 60:
            # Refresh only the operator's existing terminal ticket during this foreground trial.
            command("sudo", "-n", "-v")
            self.refresh = now()

        def read():
            pos = self.stream.tell()
            line = self.stream.readline()
            if not line.endswith("\n"):
                self.stream.seek(pos)
                expect(self.proc.poll() is None, "Controller exited early")
                return None
            return json.loads(line)

        e = wait_for(read, 15, "Controller stream stalled")
        key = e["session"], e.get("round", 0)
        wait_for(lambda: self.db.execute("SELECT 1 FROM frames WHERE session=? AND seq=?", key).fetchone(),
                 5, f"Frame {key} never reached SQLite")
        expect(self.samples and now()-self.samples[-1]["end"] < 3, "Client witness stalled")
        if self.last and e["event"] == "decision":
            expect(e["session"] == self.last["session"] and e["round"] == self.last.get("round", 0)+1,
                   "Controller sequence gap")
            if "completed_mono" in self.last:
                expect(0 < e["completed_mono"]-self.last["completed_mono"] <= 10, "Collection gap")
            # On an external selection the controller deliberately skips classification
            # and clears counters. Require a real healthy pair and the exact reset shape.
            if e["reason"] == "route_resynchronized":
                expect(e["outcome"] == "observed" and e["states"] == dict.fromkeys(PATHS, "unknown")
                       and e["measured"] == HEALTHY and not any(e["good_after"].values())
                       and not any(e["bad_after"].values()), "Incorrect manual resynchronization")
            else:
                expect(e["measured"] == e["states"] and "unknown" not in e["states"].values(),
                       f"Invalid decision: {e}")
            expect(e["previous_route"] == self.route, "Unaccounted route change")
        self.last = e
        self.traces.append(e)
        return e

    @contextmanager
    def controller(self, number):
        path = self.folder/f"controller-{number}.jsonl"
        args = ["sudo", "-n", "--", HELPER, "controller", "--api"]
        if number == 2:
            args.append("--test-actuator")
        with path.open("xb") as out, path.open() as self.stream:
            self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out, process_group=0)
            with finalize("Controller shutdown", stop_controller, self.proc):
                start = self.next_frame()
                expect(start["event"] == "startup" and start["euid"] == 65534 and
                       start["new_route"] == self.route and start["outcome"] == "observed",
                       f"Invalid startup: {start}")
                self.log(f"Controller {number} started", event=start)
                yield start["session"]
            expect(not self.stream.read(), "Unexamined controller output at shutdown")
        until(self.c, "status", lambda s: s["controller"] == "offline" and s["stale"]
              and s["active_route"] is None, 10)

    def wait(self, predicate, seconds=60, outcomes=("held",)):
        end = now()+seconds
        while now() < end:
            e = self.next_frame()
            if e["outcome"] in outcomes and predicate(e):
                return e
            expect(e["outcome"] == "held" and e["new_route"] == self.route, f"Unexpected decision: {e}")
        raise RuntimeError(f"Condition not reached: {self.last}")

    def warm(self):
        e = self.wait(lambda x: x["states"] == HEALTHY and min(x["healthy_streak"].values()) >= 6
                      and x["hold_remaining_s"] == 0)
        s = get(self.c, "status")
        expect(not s["stale"] and s["active_route"] == self.route and s["session"] == e["session"]
               and s["round"] == e["round"] and s["applied_revision"] == s["saved_revision"],
               "API and controller diverged")
        self.capture(self.route)

    def automatic(self, enabled):
        settings = get(self.c, "config")["requested"]
        settings["policy"]["auto_failback"] = enabled
        saved = self.c.put("/api/config", json=settings)
        expect(saved.status_code == 202, "Policy update rejected")
        revision = saved.json()["revision"]
        self.wait(lambda e: e["config_revision"] == revision)
        current = get(self.c, "config")
        expect(current["applied"] and current["observed"]["policy"] == settings["policy"],
               "Policy did not apply")
        self.log(f"Automatic return {enabled}", settings=saved.json())

    def link(self, event, kind):
        identity = event_row(self.db, event, kind)
        self.linked.append(identity)
        return dict(event_id=identity, session=event["session"], round=event["round"])

    def select_backup(self):
        stamp, route = self.operate("select", BACKUP)
        lookup(route, BACKUP)
        e = self.wait(lambda x: x["reason"] == "route_resynchronized" and x["new_route"] == BACKUP,
                      outcomes=("observed",))
        self.route = BACKUP
        self.client_after(stamp, BACKUP)
        self.log("Manual backup setup", **self.link(e, "manual_route"), capture=self.capture(BACKUP))

    def switch(self, origin, target, reason, retry=False):
        offset = len(self.traces)
        e = self.wait(lambda x: x["outcome"] in SWITCH, outcomes=SWITCH)
        expect(e["reason"] == reason and e["target"] == e["new_route"] == target and
               e["hold_remaining_s"] == 0 and e["states"][target] == "healthy", f"Wrong switch: {e}")
        if retry:
            expect(e["outcome"] == "reconciled" and e["detail"] ==
                   "Acceptance trial: discarded route write acknowledgement", "Retry was not reconciled")
        else:
            expect(e["outcome"] == "verified", "Unexpected actuator reconciliation")
        emergency = reason == "active_unhealthy"
        if emergency:
            expect(e["unhealthy_streak"][self.route] >= 3 and e["healthy_streak"][target] >= 3,
                   "Unqualified failover")
            if not retry:
                expect(e["unhealthy_streak"][self.route] == 3 and 0 <= e["verified_mono"]-origin <= 20,
                       "Missed default failover target")
        else:
            expect(e["healthy_streak"][PRIMARY] >= 6, "Premature failback")
            expect(not any(t["healthy_streak"][PRIMARY] >= 6 and t["hold_remaining_s"] == 0
                           for t in self.traces[offset:-1]), "Missed eligible automatic return")
        lookup(e["lookup"], target)
        self.route = target
        key = self.link(e, "failover" if emergency else "failback")
        stamp = e["verified_mono"]
        capture = self.capture(target)
        first = self.client_after(stamp, target)
        result = dict(**key, outcome=e["outcome"], verified_mono=stamp,
                      route_s=round(stamp-origin, 3), client_s=round(first["end"]-origin, 3),
                      capture=capture, lookup=e["lookup"], first_http=first)
        self.log(reason, **result)
        return result

    def cycle(self, wan, index, trial=False):
        other, = set(PATHS)-{wan}
        label = "actuator" if trial else f"{wan}-{index}"
        self.log(label)
        if wan == BACKUP:
            self.select_backup()
        self.warm()
        expect(self.route == wan, "Target WAN must be active")
        fault, _ = self.operate("outage", wan)
        bad = self.wait(lambda x: x["states"] == {wan:"down", other:"healthy"})
        expect(bad["completed_mono"] >= fault, "Fault timing ambiguous")
        if trial:
            failed = self.wait(lambda x: x["outcome"] == "failed", outcomes=("failed",))
            expect(failed["detail"] == "Acceptance trial: refused route write" and
                   failed["target"] == other and failed["new_route"] == wan and
                   failed["unhealthy_streak"][wan] == 3 and failed["bad_after"][wan] == 0,
                   f"Unexpected failed write: {failed}")
            lookup(failed["lookup"], wan)
            expect(lab("status")["active"] == wan, "Failed write changed route")
            error = self.link(failed, "routing_error")
        switch = self.switch(fault, other, "active_unhealthy", retry=trial)
        if trial:
            retry_s = switch["verified_mono"] - failed["verified_mono"]
            expect(retry_s >= 30, "Retry inside hold-down")
            self.summary["actuator"] = dict(**error, retained=wan, retry_s=round(retry_s, 3),
                                             reconciled_event=switch["event_id"])
        restored, _ = self.operate("restore", wan)
        recovered = self.wait(lambda x: x["states"] == HEALTHY)
        row = dict(trial=label, impaired_wan=wan, fault_ack=fault, restore_ack=restored, failover=switch,
                   detection_s=round(bad["completed_mono"]-fault, 3),
                   recovery_detection_s=round(recovered["completed_mono"]-restored, 3))
        if wan == PRIMARY:
            row["failback"] = self.switch(restored, PRIMARY, "primary_recovered")
            end = row["failback"]["first_http"]["end"]
        else:
            good = self.wait(lambda x: x["states"] == HEALTHY and x["healthy_streak"][BACKUP] >= 6)
            self.capture(PRIMARY)
            end = self.client_after(good["completed_mono"], PRIMARY)["end"]
        row["client"] = continuity(self.samples, fault, end)
        expect(row["client"]["failed"] > 0, "Outage not observed by client")
        row["measurements"] = stats(self.db, bad["session"], bad["round"], self.last["round"])
        self.summary["cycles"].append(row)
        self.log(label+" complete", **row)

    def dual(self):
        self.warm()
        backup, _ = self.operate("outage", BACKUP)
        primary, _ = self.operate("outage", PRIMARY)
        both = self.wait(lambda e: set(e["states"].values()) == {"down"})
        held = self.wait(lambda e: e["reason"] == "neither_path_healthy" and
                         min(e["unhealthy_streak"].values()) >= 3)
        expect(lab("status")["active"] == PRIMARY, "Dual outage changed route")
        event = event_row(self.db, held, "decision")
        restored, _ = self.operate("restore", PRIMARY)
        self.operate("restore", BACKUP)
        good = self.wait(lambda e: e["states"] == HEALTHY)
        first = self.client_after(restored, PRIMARY)
        result = continuity(self.samples, primary, first["end"])
        expect(result["failed"] > 0, "No client evidence of dual failure")
        self.summary["dual"] = dict(event_id=event, overlap_s=restored-primary, injection_skew_s=primary-backup,
                                    detection_s=both["completed_mono"]-primary,
                                    recovery_s=good["completed_mono"]-restored, client=result,
                                    capture=self.capture(PRIMARY))

    def soak(self):
        self.warm()
        expect(not lab("status")["faults"], "Fault survived into baseline")
        rounds = [self.last]
        start = self.last["completed_mono"]
        self.log("Starting 1800-second uninterrupted baseline")
        while rounds[-1]["completed_mono"] - start < SOAK:
            e = self.wait(lambda _: True)
            expect(e["states"] == HEALTHY and e["new_route"] == PRIMARY, "Unhealthy soak round")
            rounds.append(e)
            if len(rounds) % 12 == 0:
                self.log(f"Baseline {e['completed_mono']-start:.1f} s")
                s = get(self.c, "status")
                expect(not s["stale"] and s["session"] == e["session"] and s["round"] == e["round"]
                       and s["active_route"] == PRIMARY, "Baseline API mismatch")
        self.client_after(e["completed_mono"], PRIMARY)
        result = soak_checks(rounds, self.samples)
        result["measurements"] = stats(self.db, e["session"], rounds[0]["round"], e["round"])
        expect(all(m["missing_rtt"] == m["missing_loss"] == 0
                   for m in result["measurements"].values()), "Missing baseline metrics")
        result["capture"] = self.capture(PRIMARY)
        self.summary["soak"] = result
        self.log("Soak verified", **result)

    def run(self):
        defaults = get(self.c, "config")["defaults"]
        expect(get(self.c, "config")["requested"] == defaults, "Unexpected initial configuration")
        self.summary["defaults"] = defaults
        with self.controller(1) as original:
            self.wait(lambda e: e["states"] == HEALTHY)
            replay = request(self.c, "verify-route")
            expect(replay["outcome"] == "confirmed", "Replayed verify request failed")
            for n in range(1, 4):
                self.cycle(PRIMARY, n)
            self.automatic(False)
            for n in range(1, 4):
                self.cycle(BACKUP, n)
            self.automatic(True)
            self.dual()
            self.operate("outage", BACKUP)
            last = self.wait(lambda e: e["states"] == {PRIMARY:"healthy", BACKUP:"down"})
            stopped = now()
        self.capture(PRIMARY)
        with self.controller(2) as replacement:
            expect(original != replacement, "Session reused after restart")
            first = self.wait(lambda _: True)
            expect(first["round"] == 1 and first["states"] == last["states"] and
                   first["unhealthy_streak"][BACKUP] == 1 and first["hold_remaining_s"] > 0,
                   "Controller did not start fresh under impairment")
            self.summary["restart"] = dict(previous_session=original, session=replacement,
                stop_to_first_round_s=first["completed_mono"]-stopped,
                observation_gap_s=first["completed_mono"]-last["completed_mono"],
                retained=PRIMARY, capture=self.capture(PRIMARY))
            self.operate("restore", BACKUP)
            self.cycle(PRIMARY, 1, trial=True)
            effective = get(self.c, "config")
            expect(effective["applied"] and effective["observed"] == effective["defaults"],
                   "Default settings not restored for soak")
            self.soak()
            self.wait(lambda e: e["states"] == HEALTHY)
        traces = [json.loads(line) for path in sorted(self.folder.glob("controller-*.jsonl"))
                  for line in path.read_text().splitlines()]
        expect(traces == self.traces, "Unread controller decisions")
        self.summary["audit"] = audit(self.db, traces, self.linked)
        expect(all(0 < b["start"]-a["start"] < 2 for a,b in zip(self.samples,self.samples[1:])),
               "Missed HTTP witness interval")
        expect(len(self.summary["cycles"]) == 7, "Incomplete trials")


def preflight():
    expect(os.geteuid() != 0, "Use an ordinary WSL account")
    expect(not os.path.lexists(f"/run/netpilot-api-{os.getuid()}.sock"), "Existing operator socket")
    with ZipFile(Path(HELPER).with_name("controller.pyz")) as archive:
        for pkg in ("monitoring", "controller"):
            for src in (Path("backend")/pkg).glob("*.py"):
                expect(archive.read(pkg+"/"+src.name) == src.read_bytes(), f"Installed archive mismatch: {src}")


def run(folder, summary):
    preflight()
    expect(Path(HELPER).read_bytes() == Path("lab/netpilot_lab.py").read_bytes(), "Installed helper mismatch")
    expect(lab("status")["phase"] == "absent", "Clean lab required")
    before = snapshot()
    workers = {}

    def cleanup():
        cleanup_trial(before, diagnostics=folder)
        for record in workers.values():
            expect(not living({"pid":record["pid"], "start":record["start"]}), "Service worker survived")
        summary["cleanup"] = dict(host_matches=True, unrelated_unchanged=True, lab_absent=True,
                                  service_workers_gone=len(workers), operator_socket_absent=True)

    lab("setup")
    with finalize("Lab cleanup", cleanup):
        lab("start")
        status = lab("status")
        workers.update(status["workers"])
        expect(len(workers) == 4 and all(w["running"] and w["euid"] == 65534 and not w["cap_eff"]
                                         for w in workers.values()), "Service inventory mismatch")
        with tempfile.TemporaryDirectory(dir=folder) as temp:
            directory = Path(temp)
            def preserve():
                # The API has released its writer. Preserve even a partial WAL on failure.
                for path in directory.glob("netpilot.sqlite3*"):
                    if path.name in ("netpilot.sqlite3", "netpilot.sqlite3-wal"):
                        shutil.copyfile(path, folder/path.name)
            with finalize("SQLite snapshot", preserve), api(directory) as c:
                c.headers["Authorization"] = "Bearer "+(directory/"operator.token").read_text().strip()
                uri = (directory/"netpilot.sqlite3").resolve().as_uri()+"?mode=ro"
                with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
                    with witness(folder) as samples:
                        Trial(folder,c,db,samples,summary).run()
                    successful = sum(r["ok"] for r in samples)
                    summary["requests"] = dict(successful=successful, failed=len(samples)-successful)
        status = lab("status")
        expect(not status["faults"] and status["active"] == PRIMARY, "Final baseline failed")


def main():
    if sys.argv[1:] == ["--preflight"]:
        preflight()
        return
    expect(sys.argv[1:] == ["--live"] and os.geteuid() != 0, "Use bash tests/run_phase6_live.sh")
    folder = Path(tempfile.mkdtemp(dir="var/phase6", prefix="run-"))
    print("Private evidence directory", folder, flush=True)
    summary = dict(started_utc=utc(), status="INCOMPLETE", cycles=[],
                   clock_resolution_s=time.get_clock_info("monotonic").resolution,
                   kernel=os.uname().release)
    def interrupt(sig, frame):
        raise KeyboardInterrupt(f"Interrupted by signal {sig}")
    signal.signal(signal.SIGTERM, interrupt)
    start = now()
    try:
        run(folder, summary)
        summary["status"] = "PASS"
    except BaseException as exc:
        summary.update(status="FAILED", error=repr(exc), secondary=getattr(exc,"__notes__",[]))
        raise
    finally:
        summary.update(ended_utc=utc(), elapsed_s=now()-start)
        (folder/"summary.json").write_text(json.dumps(summary, indent=2)+"\n")
        (folder/"summary.md").write_text(render(summary))
        print("Validation summary", folder/"summary.md", flush=True)
    print("PASS Phase 6 live acceptance")


if __name__ == "__main__":
    main()
