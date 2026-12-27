"""Opt-in real WSL trial. Without --live, only synthetic probes and a temporary socket are used."""
import argparse
import asyncio
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

from phase4_live import HELPER, RUNTIME, api, expect, get, history_period, lab, snapshot, until

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def browser(directory, url, live, phase5e):
    args = ["node", "tests/controls.mjs", str(url), "live" if live else "fixtures", str(directory)]
    if phase5e:
        args.append("phase5e")
    with subprocess.Popen(args, cwd="frontend", stdin=subprocess.PIPE) as proc:
        try:
            proc.stdin.write((directory/"operator.token").read_bytes())
            proc.stdin.close()
            deadline = time.monotonic()+200
            captures = []
            while proc.poll() is None:
                expect(time.monotonic() < deadline, "Browser trial timeout")
                for name in ("backup", "primary"):
                    if live and name not in captures and (directory/("check-"+name)).exists():
                        result = lab("capture")
                        other = "backup" if name == "primary" else "primary"
                        counts = result["capture"]
                        expect(result["active"] == name and counts[name]["count"] > 0 and
                               counts[other]["count"] == 0, "Unexpected forwarding")
                        captures.append(name)
                        (directory/("verified-"+name)).touch()
                time.sleep(.2)
            expect(proc.returncode == 0, "Browser checks failed")
            if live:
                expect(captures == ["backup", "primary"], "Missing capture")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()


async def isolated(directory, phase5e=False):
    """Use real API, SQLite, controller and bridge with synthetic sensor and actuator only."""
    import uvicorn
    from backend.api.app import create_app
    from test_phase4 import Bridge, Config, Controller, Policy, PATHS, record, fixture

    route, revision = "primary", 0
    profiles = {name:dict(delay_ms=0, loss_percent=0) for name in ("primary","backup")}

    async def rpc(op, **fields):
        nonlocal revision, route
        if op == "simulation":
            if p := fields.get("profile"):
                expect(p["revision"] == revision, "Unexpected profile revision")
                for name in profiles:
                    if p["wan"] in ("all", name):
                        profiles[name] = {k:p[k] for k in profiles[name]}
                revision += 1
            return dict(outcome="confirmed" if p else "observed",
                        simulation=dict(profiles=profiles.copy(), revision=revision))
        if op == "select":
            route = fields["target"]
        return dict(route=route, revision=0, outcome="verified")

    ctrl = Controller(Config(), Policy(hold_down=0), PATHS, rpc, lambda _:None)
    b = Bridge(ctrl, {"simulation":True})
    ctrl.emit = b.publish
    await ctrl.start()

    async def generate():
        n = 0
        while True:
            await asyncio.sleep(.75)
            n += 1
            config = b.before_round()
            profile = profiles["primary"]
            loss = profile["loss_percent"]
            state = "down" if loss == 100 else "degraded" if loss or profile["delay_ms"] else "healthy"
            r = record(n, time.monotonic(), state)
            r["config"] = asdict(config)
            base = fixture(n)["record"]["wans"]
            for name, sample in r["wans"].items():
                for key in ("route","icmp","dns","http"):
                    sample[key] = {**base[name][key], **sample[key], "reason":None}
                stamp = datetime.now(timezone.utc).isoformat()
                sample.update(started_at=stamp, completed_at=stamp, transition=None, reasons=[])
            if 0 < loss < 100:
                r["wans"]["primary"]["icmp"].update(mean_rtt_ms=1,received=3,loss_percent=40)
            r.update(started_at=stamp,completed_at=stamp)
            await b.round(r)
            # Let the real API expire one synthetic outage frame between preset and click.
            if phase5e and (directory/"pause-fixture").exists():
                async with asyncio.timeout(12):
                    while not (directory/"resume-fixture").exists():
                        await asyncio.sleep(.05)

    endpoint = directory/"test.sock"
    async with await asyncio.start_unix_server(b.handle, path=endpoint):
        with closing(socket.socket()) as sock:
            sock.bind(("127.0.0.1",0))
            server = uvicorn.Server(uvicorn.Config(create_app(directory,endpoint=endpoint),log_level="warning"))
            task = asyncio.create_task(server.serve(sockets=[sock]))
            sensor = asyncio.create_task(generate())
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        await asyncio.sleep(.1)
                await asyncio.to_thread(browser,directory,f"http://127.0.0.1:{sock.getsockname()[1]}",False,phase5e)
            finally:
                sensor.cancel()
                server.should_exit=True
                await asyncio.gather(sensor,task,return_exceptions=True)


@contextmanager
def finalize(label, operation, *args):
    """Preserve the trial traceback if teardown also fails. Teardown alone still fails the run."""
    try:
        yield
    except BaseException as original:
        try:
            operation(*args)
        except BaseException as secondary:
            original.add_note(f"{label} also failed: {secondary!r}")
        raise
    else:
        operation(*args)


def stop_controller(proc):
    if proc.poll() is None:
        lab("stop-controller")
    expect(proc.wait(timeout=15)==0,"Controller exit failed")


def cleanup_trial(before, *, diagnostics=None):
    try:
        lab("cleanup")
        lab("cleanup")
        expect(before==snapshot() and not RUNTIME.exists() and
               not Path(f"/run/netpilot-api-{os.getuid()}.sock").exists(),"Inventory mismatch")
    except Exception as failure:
        # Never retry a refused cleanup. Preserve the surviving inventory immediately.
        try:
            from phase5e_diagnose import collect
            if diagnostics is None:
                collect()
            else:
                collect(diagnostics)
        except Exception as diagnostic:
            print("Read-only inventory failed:", repr(diagnostic), flush=True)
        print("Lab cleanup failed:", failure, flush=True)
        raise
    print("Cleanup verified. Host routes, links and namespace inventory unchanged.")


def real(directory, phase5e=False):
    expect(Path(HELPER).read_bytes()==Path("lab/netpilot_lab.py").read_bytes(), "Helper mismatch")
    with ZipFile(Path(HELPER).with_name("controller.pyz")) as archive:
        for folder in ("controller","monitoring"):
            for path in (Path("backend")/folder).glob("*.py"):
                expect(archive.read(folder+"/"+path.name)==path.read_bytes(),"Controller mismatch")
    expect(lab("status")["phase"]=="absent","Clean lab required")
    before=snapshot()
    period=history_period(datetime.now(timezone.utc))
    lab("setup")
    with finalize("Lab cleanup", cleanup_trial, before):
        lab("status")  # Retain original veth fingerprints even if the partial journal loses a peer.
        lab("start")
        with api(directory) as c:
            proc=subprocess.Popen(["sudo","--",HELPER,"controller","--api","--simulation"])
            with finalize("Controller shutdown", stop_controller, proc):
                until(c,"status",lambda s:s["simulation"] is not None)
                browser(directory,c.base_url,True,phase5e)
                state=get(c,"status")
                expect(state["active_route"]=="primary","Expected primary after recovery")
                expect(all(not any(p.values()) for p in state["simulation"]["profiles"].values()),"Faults remain")
                report=get(c,"reports",**period)
                print("Live summary",report,flush=True)
                expect(report["switches"]==2 and not report["collection_gaps"],"Switch or gap count")
                events=get(c,"events",kind="operator_result",limit=200,**period)["items"]
                expect(len(events)==10 and len({e["payload"]["id"] for e in events})==10 and
                       all(e["payload"]["outcome"]=="confirmed" for e in events),"Action outcomes")
                saved=get(c,"config")["requested"]
        with api(directory) as c:
            expect(get(c,"config")["requested"]==saved,"Configuration restart mismatch")
    print("PASS Phase 5E live acceptance" if phase5e else "PASS Phase 5D live acceptance")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--phase5e",action="store_true")
    args=parser.parse_args()
    expect(os.geteuid()!=0,"Run as ordinary operator")
    with TemporaryDirectory(prefix="netpilot-controls-") as tmp:
        if args.live:
            real(Path(tmp),args.phase5e)
        else:
            asyncio.run(isolated(Path(tmp),args.phase5e))
