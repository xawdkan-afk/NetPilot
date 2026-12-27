"""Opt-in, isolated Phase 4 WSL run. Use the installed controller, a private database and loopback HTTP."""
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from uuid import uuid4
from zipfile import ZipFile

import httpx
from phase1_live import HELPER, RUNTIME, command, expect, lab, snapshot


@contextmanager
def api(directory):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        base = f"http://127.0.0.1:{listener.getsockname()[1]}"
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "backend.api.app:app",
                                 "--fd", str(listener.fileno()), "--log-level", "warning"],
                                pass_fds=(listener.fileno(),), env={**os.environ, "NETPILOT_DATA": str(directory)})
        try:
            with httpx.Client(base_url=base, trust_env=False, timeout=8) as client:
                for _ in range(100):
                    expect(proc.poll() is None, "API server stopped")
                    try:
                        if client.get("/api/status").status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(.1)
                else:
                    raise RuntimeError("API startup timeout")
                yield client
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
                raise


def get(c, path, **params):
    r = c.get("/api/"+path, params=params)
    r.raise_for_status()
    return r.json()


def until(c, path, predicate, timeout=35):
    end = time.monotonic() + timeout
    previous = None
    while time.monotonic() < end:
        value = get(c, path)
        if path == "status":
            summary = {k: value[k] for k in ("round", "session", "applied_revision", "controller", "stale",
                                             "active_route", "healthy_streak", "hold_remaining_s")}
            summary["states"] = {k: w["state"] for k, w in value["wans"].items()}
            if summary != previous:
                print("API status", json.dumps(summary), flush=True)
                previous = summary
        if predicate(value):
            return value
        time.sleep(.3)
    raise RuntimeError(f"Timeout waiting for {path}: {value}")


def configure(c, directory):
    expect(get(c, "status")["controller"] == "offline", "Expected offline controller")
    expect(c.get("/docs").status_code == 200, "Interactive docs missing")
    settings = get(c, "config")["requested"]
    expect(c.put("/api/config", json=settings).status_code == 401, "Unauthenticated write")
    token = (directory/"operator.token").read_text().strip()
    c.headers["Authorization"] = "Bearer " + token
    settings["monitor"].update(interval=2, timeout=1)
    settings["policy"].update(auto_failback=False, hold_down=8)
    invalid = {**settings, "policy": {**settings["policy"], "failures": 0}}
    expect(c.put("/api/config", json=invalid).status_code == 422, "Invalid policy accepted")
    expect(get(c, "config")["requested"]["revision"] == settings["revision"], "Invalid revision changed")
    r = c.put("/api/config", json=settings)
    expect(r.status_code == 202, r.text)
    return r.json()


def request(c, kind):
    cmd = {"id": str(uuid4()), "kind": kind}
    first = c.post("/api/actions", json=cmd)
    expect(first.status_code == 202 and first.json()["outcome"] == "requested", first.text)
    replay = c.post("/api/actions", json=cmd)
    expect(replay.status_code == 200 and replay.json()["id"] == cmd["id"], "Duplicate request")
    result = until(c, "actions/"+cmd["id"], lambda x: x["outcome"] not in ("requested","dispatched"))
    print("action", kind, result["outcome"], flush=True)
    return result


def stream_check(c):
    started = time.monotonic()
    with c.stream("GET", "/api/live") as response:
        response.raise_for_status()
        expect(response.headers["content-type"].startswith("text/event-stream"), "Expected SSE")
        samples = []
        session = None
        for line in response.iter_lines():
            elapsed = time.monotonic() - started
            expect(elapsed < c.timeout.read, f"SSE deadline reached after rounds {samples}")
            if not line.startswith("data: "):
                continue
            status = json.loads(line[6:])
            n = status.get("round")
            print(f"SSE +{elapsed:.3f}s", {k: status.get(k) for k in
                  ("session", "round", "observed_at", "controller", "monitoring", "stale", "storage")}, flush=True)
            session = session or status.get("session")
            expect(session and status.get("session") == session, "SSE controller disconnected or changed")
            expect(status["storage"] == "ok" and type(n) is int and n > 0, "Invalid SSE observation")
            # A freshness transition republishes the last round without a new measurement.
            if status["stale"] and samples and n == samples[-1]:
                continue
            expect(not status["stale"] and status["monitoring"] == "live" and
                   set(status["wans"]) == {"primary", "backup"}, "Expected a fresh two-WAN round")
            samples.append(n)
            if len(samples) == 2:
                break
        expect(len(samples) == 2 and samples[1] > samples[0], f"Live stream stalled: {samples}")
        print("SSE rounds", samples, flush=True)


def recovery_ready(status, switched, settings):
    streak = status["healthy_streak"] or {}
    return (not status["stale"] and status["session"] == switched["session"]
            and status["applied_revision"] == settings["revision"]
            and status["active_route"] == "backup" and status["round"] > switched["round"]
            and status["wans"]["primary"]["state"] == status["wans"]["backup"]["state"] == "healthy"
            and streak.get("primary", 0) >= settings["policy"]["recovery"]
            and status["hold_remaining_s"] == 0)


def history_period(started):
    # Isolated run. Keep the same 24-hour window even if UTC steps back during the trial.
    return dict(start=(started - timedelta(hours=12)).isoformat(),
                end=(started + timedelta(hours=12)).isoformat())


def trial(c, settings, period, before_outage=None):
    effective = until(c, "config", lambda x: x["applied"] and x["observed"] == settings)["observed"]
    print("effective configuration", effective, flush=True)
    duplicate = command("sudo", "--", HELPER, "controller", "--rounds", "1", success=False)
    expect(duplicate.returncode and "already owns" in duplicate.stderr, "Controller lease failed")
    stream_check(c)
    expect(request(c, "verify-route")["outcome"] == "confirmed", "Route verification failed")
    baseline = until(c, "status", lambda x: x["round"] and x["round"] >= 12 and not x["stale"], 55)
    expect(baseline["active_route"] == "primary", "Initial route mismatch")
    print("baseline", json.dumps(baseline), flush=True)
    if before_outage:
        before_outage(c, effective)
    lab("outage", "primary")
    switched = until(c, "status", lambda x: x["active_route"] == "backup")
    print("failover", json.dumps(switched), flush=True)
    expect(switched["wans"]["primary"]["icmp"]["mean_rtt_ms"] is None, "Fabricated outage latency")
    expect(lab("capture")["active"] == "backup", "Backup forwarding mismatch")
    lab("restore", "primary")
    ready = until(c, "status", lambda x: recovery_ready(x, switched, effective))
    print("recovery before request", {k: ready[k] for k in
          ("session", "round", "applied_revision", "healthy_streak", "hold_remaining_s")}, flush=True)
    result = request(c, "request-failback")
    expect(result["outcome"] == "confirmed", str(result))
    decision = result["result"]
    expect(decision["reason"] == "requested_failback" and decision["hold_remaining_s"] == 0
           and decision["healthy_streak"]["primary"] >= effective["policy"]["recovery"], str(decision))
    expect(lab("capture")["active"] == "primary", "Primary forwarding mismatch")
    returns = get(c, "events", kind="failback", **period)["items"]
    expect(len(returns) == 1 and returns[0]["payload"]["reason"] == "requested_failback",
           f"Expected one requested return, got {returns}")
    page = get(c, "measurements", limit=3, **period)
    following = get(c, "measurements", limit=3, cursor=page["next_cursor"], **period)
    expect(len({x["id"] for x in page["items"]+following["items"]}) == 6, "Pagination overlap")
    expect(get(c,"events",kind="health", **period)["items"], "Missing health transitions")
    return result["id"]


def main(browser=None, before_outage=None):
    expect(os.geteuid() != 0, "Ordinary WSL operator required")
    expect(Path(HELPER).read_bytes() == Path("lab/netpilot_lab.py").read_bytes(), "Refresh helper")
    with ZipFile(Path(HELPER).with_name("controller.pyz")) as archive:
        for folder in ("controller", "monitoring"):
            for path in (Path("backend")/folder).glob("*.py"):
                expect(archive.read(folder+"/"+path.name)==path.read_bytes(), "Refresh controller")
    started = datetime.now(timezone.utc)
    period = history_period(started)
    print(started.isoformat(), os.uname().release, period, flush=True)
    expect(lab("status")["phase"]=="absent", "Clean start required")
    before = snapshot()
    lab("setup")
    try:
        lab("start")
        with tempfile.TemporaryDirectory(prefix="netpilot-acceptance-") as tmp:
            directory = Path(tmp)
            with api(directory) as c, (browser(c) if browser else nullcontext()) as witness:
                settings = configure(c, directory)
                # Inherit the acceptance log so no decision is lost between HTTP polls.
                proc = subprocess.Popen(["sudo","--",HELPER,"controller","--api"])
                try:
                    action = trial(c, settings, period, before_outage)
                    if witness:
                        witness()  # Observe the verified return before stopping the controller.
                finally:
                    if proc.poll() is None:
                        lab("stop-controller")
                    expect(proc.wait(timeout=15)==0, "Controller exit failed")
                stopped = until(c, "status", lambda x: x["controller"]=="offline")
                expect(stopped["stale"] and stopped["active_route"] is None, "Stopped data still current")
                report = get(c, "reports", **period)
                print("before restart", report, flush=True)
                expect(report["switches"]==2 and report["collection_gaps"]==0, str(report))
                expect(all(report["wans"][k]["samples"] == stopped["round"] >= 12 for k in ("primary","backup")),
                       f"Incomplete history through round {stopped['round']}")
            with api(directory) as c:
                after = get(c,"reports",**period)
                print("after restart", after, flush=True)
                expect(after == report, "Restart report mismatch")
                expect(get(c,"config")["requested"]==settings, "Configuration lost")
                expect(get(c,"actions/"+action)["outcome"]=="confirmed", "Action lost")
                events = get(c,"events",kind="failover",**period)["items"]
                expect(len(events)==1 and events[0]["payload"]["reason"]=="active_unhealthy", "Switch lost")
    finally:
        lab("cleanup")
        lab("cleanup")
        sock = Path(f"/run/netpilot-api-{os.getuid()}.sock")
        expect(before == snapshot() and not RUNTIME.exists() and not sock.exists(), "Cleanup mismatch")
        print("Cleanup verified: host routes, links and namespace inventory unchanged", flush=True)
    print("PASS Phase 4 live acceptance: observations, SSE, controls, captures, restart and host inventory")


if __name__ == "__main__":
    main()
