"""Synthetic Phase 6 checks. No namespaces, real-time waits or operational history."""
import asyncio
from contextlib import contextmanager, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import phase6_live as live
from phase6_evidence import PATHS, audit, continuity, forwarding, render, soak_checks
from lab import netpilot_lab as lab
from test_phase4 import Bridge, Config, Controller, Policy, Store, record, PATHS as PROBES
from backend.api.models import Command, Settings


def route(wan):
    dev, gateway = PATHS[wan]
    return dict(dev=dev, gateway=gateway, dst=lab.VIP, iif="r-lan", **{"from":"10.77.0.2"})


def capture(wan):
    return dict(active=wan, capture={w:dict(count=10 if w==wan else 0) for w in PATHS},
                client_result=dict(http_body=wan, http_status=200, dns_A=lab.VIP, received=2, sent=2))


class SimulatedTrial(live.Trial):
    """Exercise the entire driver against the real policy, bridge, journal logic and temporary Store."""
    def __init__(self, folder, store):
        self.clock = 100.
        self.kernel = "primary"
        self.state = {}
        self.store = store
        self.health = dict(live.HEALTHY)
        super().__init__(folder, self, store.db, [], {"cycles":[], "started_utc":"fixture", "status":"TEST"})

    def tick(self, seconds):
        for _ in range(seconds):
            self.clock += 1
            ok = self.health[self.kernel] == "healthy"
            self.samples.append(dict(start=self.clock-.8, end=self.clock, ok=ok,
                                     http="200" if ok else "000", wan=self.kernel if ok else None))

    def operate(self, op, wan=None):
        if op == "select":
            self.kernel = wan
            self.state["route_revision"] = self.state.get("route_revision", 0)+1
            return self.clock, route(wan)
        if op in ("outage", "restore"):
            self.health[wan] = "down" if op == "outage" else "healthy"
            return self.clock, {}
        assert op == "capture"
        return self.clock, capture(self.kernel)

    def client_after(self, stamp, wan):
        self.tick(1)
        return super().client_after(stamp, wan)

    def get(self, path):
        settings = self.store.settings()
        if path == "config":
            return dict(defaults=Settings.defaults(settings["revision"]).model_dump(), requested=settings,
                        observed=settings, applied=True)
        return dict(stale=False, active_route=self.kernel, session=self.bridge.session,
                    round=self.seq, saved_revision=settings["revision"], applied_revision=self.bridge.revision)

    def put(self, path, json):
        new = self.store.update(Settings(**json))
        return Mock(status_code=202, json=lambda:new)

    def request(self, kind):
        cmd = Command(id=uuid4(),kind=kind)
        self.store.request(cmd, self.bridge.session, 15)
        self.bridge.action = self.store.dispatch(self.bridge.session)
        self.next_frame()
        return self.store.action(str(cmd.id))

    def replace(self, ns, *args):
        assert ns == lab.ROUTER and args[:3] == ("route", "replace", "default")
        self.kernel = next(wan for wan, path in PATHS.items() if path[0] == args[-1])

    async def rpc(self, op, **kw):
        return lab.controller_transaction(self.state, dict(op=op, **kw))

    @contextmanager
    def controller(self, number):
        self.state["controller"] = {"actuator_trial":"refuse"} if number == 2 else {}
        self.seq = 0
        def emit(e):
            self.stream = io.StringIO(json.dumps(e)+"\n")
            with (self.folder/f"controller-{number}.jsonl").open("a") as out:
                print(json.dumps(e), file=out)
        ctrl = Controller(Config(), Policy(), PROBES, self.rpc, emit, clock=lambda:self.clock)
        self.bridge = Bridge(ctrl, {})
        ctrl.emit = self.bridge.publish
        asyncio.run(ctrl.start())
        self.store.ingest(self.bridge.frames.popleft())
        super().next_frame()
        yield self.bridge.session

    def next_frame(self):
        self.tick(5)
        self.seq += 1
        self.bridge.exchange(dict(session=self.bridge.session, settings=self.store.settings()))
        self.bridge.before_round()
        r = record(self.seq, self.clock, **self.health)
        r["duration_ms"] = 0
        for w in r["wans"].values():
            w.update(reasons=[], transition=None)
        asyncio.run(self.bridge.round(r))
        self.store.ingest(self.bridge.frames.popleft())
        return super().next_frame()


class ValidationTest(unittest.TestCase):
    def test_synthetic_scenarios_and_database_reconciliation(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = Store(folder/"fixture.sqlite", 30)
        self.addCleanup(store.db.close)
        t = SimulatedTrial(folder, store)
        t.tick(1)
        for name, value in dict(now=lambda:t.clock, command=Mock(), request=SimulatedTrial.request,
                                get=SimulatedTrial.get, lab=lambda op:dict(active=t.kernel, faults={})).items():
            self.enterContext(patch.object(live, name, value))
        for name, value in dict(verified_route=lambda:(t.kernel, route(t.kernel)), verify_config=Mock(),
                                active=lambda:t.kernel, ip=t.replace, check_links=Mock(), save=Mock(),
                                time=Mock(monotonic=lambda:t.clock)).items():
            self.enterContext(patch.object(lab, name, value))
        with redirect_stdout(io.StringIO()):
            t.run()
        self.assertEqual(t.summary["soak"]["seconds"], 1800)
        self.assertEqual(t.summary["actuator"]["retained"], "primary")
        self.assertEqual(t.summary["audit"]["events"]["routing_error"], 1)
        self.assertEqual(t.summary["audit"]["events"]["failover"], 7)
        self.assertIn("primary-3",render(t.summary))
        with self.assertRaisesRegex(RuntimeError, "Unmatched routing"):
            audit(store.db,t.traces,t.linked[:-1])
        store.db.execute("DELETE FROM measurements WHERE seq=7")
        with self.assertRaisesRegex(RuntimeError, "Unmatched measurements"):
            audit(store.db,t.traces,t.linked)

    def test_missing_coverage_and_short_soak_rejected(self):
        rows = [dict(session="a", round=i, completed_mono=i*5, states=live.HEALTHY, new_route="primary",
                     previous_route="primary", outcome="held") for i in range(361)]
        for evidence in (rows[:-1], rows[1:], rows[:10]+rows[11:], rows):
            with self.assertRaises(RuntimeError):
                soak_checks(evidence, [])
        rows[20]["new_route"]="backup"
        with self.assertRaisesRegex(RuntimeError, "Baseline deviation"):
            soak_checks(rows, [])

    def test_witness_interruption_and_unverified_gap(self):
        rows = [dict(end=i,ok=ok) for i,ok in enumerate([True,False,False,True,False,True])]
        self.assertEqual(continuity(rows,.2,5),dict(successful=2,failed=3,max_success_gap_with_failure_s=3))
        with self.assertRaises(RuntimeError):
            continuity(rows,.2,2)
        bad = capture("backup")
        bad["capture"]["primary"]["count"] = 1
        with self.assertRaises(RuntimeError):
            forwarding(bad,"backup")

    def test_trial_is_terminal_only_and_conflicts_do_not_consume_it(self):
        self.assertFalse(lab.parser().parse_args(["controller"]).test_actuator)
        self.assertFalse(lab.parser().parse_args(["client-watch"]).soak)
        with self.assertRaises(lab.LabError):
            lab.serve_controller(lab.parser().parse_args(["controller","--test-actuator"]))
        state = dict(controller=dict(actuator_trial="refuse"))
        with patch.object(lab,"verified_route",return_value=("backup",{})):
            result = lab.controller_transaction(state,dict(op="select",expected="primary",target="backup",revision=0))
        self.assertEqual(result["outcome"],"conflict")
        self.assertEqual(state["controller"]["actuator_trial"],"refuse")


class ChannelLossTest(unittest.IsolatedAsyncioTestCase):
    async def test_channel_closed_after_selection_never_claims_success(self):
        """Actual IPC loss with a synthetic actuator, separate from live write reconciliation."""
        import socket
        from controller.cli import Channel

        events = []
        now = 0
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with a, b:
            b.setblocking(False)
            ctrl = Controller(Config(), Policy(), PROBES, Channel(a), events.append, clock=lambda:now)

            async def peer():
                loop = asyncio.get_running_loop()
                for op in ("peek", "read", "read", "read", "select"):
                    msg = json.loads(await loop.sock_recv(b, 1024))
                    self.assertEqual(msg["op"], op)
                    if op == "select":
                        self.assertEqual(msg["target"], "backup")
                        b.close()
                        return
                    await loop.sock_sendall(b, b'{"route":"primary","revision":0}')

            async with asyncio.timeout(3), asyncio.TaskGroup() as group:
                group.create_task(peer())
                await ctrl.start()
                for i in (1, 2):
                    now = 30+5*i
                    await ctrl.round(record(i, now, "down"))
                now += 5
                with self.assertRaises(ConnectionError):
                    await ctrl.round(record(3, now, "down"))
        self.assertEqual(events[-1]["outcome"], "uncertain")
        self.assertIsNone(events[-1]["new_route"])
        self.assertFalse(any(e["outcome"] in live.SWITCH for e in events))
