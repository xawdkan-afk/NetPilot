"""Phase 4 synthetic fixtures use temporary SQLite files and private test sockets only."""
import asyncio
from contextlib import redirect_stdout
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient
from phase4_live import history_period, recovery_ready, stream_check

from backend.api.app import create_app
from backend.api.models import Command
from backend.api.service import Service
from backend.api.storage import Store, iso
from backend.monitoring.health import DNS, HTTP, Echo, Probe

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from controller.bridge import Bridge
from controller.cli import Controller
from controller.policy import Decisions, Policy
from monitoring.health import Config
from test_phase3 import PATHS, record


def fixture(seq=1, age=0):
    at = iso(datetime.now(timezone.utc) - timedelta(seconds=age))
    wans = {}
    for name in ("primary", "backup"):
        wans[name] = dict(name=name, interface="fixture", source="fixture", target="fixture",
                          started_at=at, completed_at=at, state="unknown", reasons=["test"],
                          transition={"from": "healthy", "to": "unknown"},
                          route=asdict(Probe("ok")), icmp=asdict(Echo("missing")),
                          dns=asdict(DNS("error")), http=asdict(HTTP("missing")))
    event = dict(event="decision", timestamp=at, new_route="backup", previous_route="primary",
                 reason="active_unhealthy", outcome="verified")
    return dict(session="unit", seq=seq, revision=None, config=asdict(Config()), policy=asdict(Policy()),
                record={"wans":wans}, event=event, action=None)


class StreamCheckTests(unittest.TestCase):
    """Synthetic SSE snapshots through the acceptance driver's HTTPX reader."""

    def check(self, *snapshots):
        body = ": keepalive\n\n".join(
            "event: status\ndata: " + json.dumps(snapshot) + "\n\n" for snapshot in snapshots)
        transport = httpx.MockTransport(lambda request: httpx.Response(
            200, headers={"content-type": "text/event-stream"}, text=body))
        with httpx.Client(transport=transport, base_url="http://localhost", timeout=8) as client:
            with redirect_stdout(StringIO()):
                stream_check(client)

    def sample(self, n, session="unit", stale=False):
        return dict(session=session, round=n, observed_at=f"2026-12-20T00:00:{n:02d}Z",
                    storage="ok", controller="stale" if stale else "running",
                    monitoring="stale" if stale else "live", stale=stale,
                    wans=fixture(n)["record"]["wans"])

    def test_freshness_change_is_not_a_second_measurement(self):
        self.check(self.sample(2), self.sample(2, stale=True), self.sample(3))

    def test_two_fresh_increasing_rounds_in_one_session_required(self):
        for second in (self.sample(2), self.sample(1), self.sample(3, session="other"),
                       self.sample(2, stale=True), self.sample(3, stale=True)):
            with self.subTest(round=second["round"], stale=second["stale"], session=second["session"]):
                with self.assertRaises(RuntimeError):
                    self.check(self.sample(2), second)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.switched = {"session": "unit", "round": 17}
        self.policy = Policy(auto_failback=False, hold_down=8)
        self.settings = {"revision": "current", "policy": asdict(self.policy)}
        self.status = dict(session="unit", applied_revision="current", active_route="backup",
                           stale=False, round=26, healthy_streak={"primary": 6}, hold_remaining_s=0,
                           wans={name: {"state": "healthy"} for name in ("primary", "backup")})

    def test_elapsed_rounds_do_not_qualify_interrupted_recovery(self):
        decisions = Decisions(self.policy, 0)
        for n in range(18, 28):
            states = {"primary": "degraded" if n == 21 else "healthy", "backup": "healthy"}
            target, reason = decisions.evaluate("backup", states, 2*(n-17), manual=n == 26)
            self.assertIsNone(target)
            if n == 26:
                self.assertEqual((reason, decisions.good["primary"]), ("request_ineligible", 5))
            status = dict(self.status, round=n, healthy_streak=decisions.good,
                          hold_remaining_s=max(0, decisions.until - 2*(n-17)))
            self.assertEqual(recovery_ready(status, self.switched, self.settings), n == 27)
        self.assertEqual(decisions.evaluate("backup", states, 22, manual=True),
                         ("primary", "requested_failback"))

    def test_wait_requires_effective_policy_and_fresh_controller_evidence(self):
        for change in (dict(hold_remaining_s=.1), dict(hold_remaining_s=None), dict(healthy_streak=None),
                       dict(stale=True), dict(session="new"), dict(applied_revision="other"),
                       dict(active_route="primary"), dict(round=17)):
            with self.subTest(change=change):
                self.assertFalse(recovery_ready({**self.status, **change}, self.switched, self.settings))
        self.settings["policy"]["recovery"] = 7
        self.assertFalse(recovery_ready(self.status, self.switched, self.settings))
        self.status["healthy_streak"]["primary"] = 7
        self.assertTrue(recovery_ready(self.status, self.switched, self.settings))


class ClockTests(unittest.TestCase):
    def test_clock_steps_cannot_expire_or_revive_a_round(self):
        frame = fixture()
        frame["oldest_mono"] = 100
        frame["config"]["interval"] = 2
        # The API client starts a collector that clears the session on disconnect.
        # Give this clock test its own service without a background collector.
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        service = Service(directory, 30, directory / "unused.sock")
        self.addCleanup(service.store.db.close)
        service.store.ingest(frame)
        service.session, service.connected = frame["session"], True
        with patch("backend.api.service.time") as clock:
            clock.monotonic.return_value = 103.99
            clock.time.return_value = time.time() + 60
            self.assertEqual(service.status()["active_route"], "backup")
            clock.monotonic.return_value = 104
            clock.time.return_value = time.time()
            self.assertTrue(service.status()["stale"])
            self.assertIsNone(service.status()["active_route"])


class APITests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = create_app(self.dir, endpoint=self.dir/"missing.sock")
        self.client = self.enterContext(TestClient(self.app, base_url="http://localhost"))
        self.store = self.app.state.service.store
        self.auth = {"Authorization":"Bearer "+self.app.state.token}

    def test_chart_projection_and_event_watermark(self):
        c = self.client
        self.assertIsNone(c.get("/api/status").json()["latest_event_id"])
        for n in range(1, 21):
            frame = fixture(n, 30-n)
            w = frame["record"]["wans"]["primary"]
            w.update(state="down" if n == 7 else "healthy")
            w["icmp"].update(mean_rtt_ms=None if n == 7 else 400 if n == 12 else 5,
                             loss_percent=100 if n == 7 else 0)
            self.store.ingest(frame)
        self.assertEqual(c.get("/api/events").json()["items"][0]["id"],
                         c.get("/api/status").json()["latest_event_id"])
        rows = c.get("/api/measurements?wan=primary&bins=1").json()["items"]
        self.assertEqual([r["seq"] for r in rows], [20, 12, 7, 1])
        self.assertIsNone(rows[2]["payload"]["icmp"]["mean_rtt_ms"])
        self.assertEqual(rows[2]["payload"]["icmp"]["loss_percent"], 100)
        self.assertNotEqual(rows[0]["mean_rtt_ms_segment"], rows[-1]["mean_rtt_ms_segment"])
        self.assertEqual(c.get("/api/measurements?bins=241").status_code, 422)
        self.assertEqual(c.get("/api/measurements?bins=10&cursor=3").status_code, 422)

    def test_offline_docs_and_rejection(self):
        c = self.client
        self.assertEqual(c.get("/docs").status_code, 200)
        self.assertIn("/api/live", c.get("/openapi.json").json()["paths"])
        status = c.get("/api/status").json()
        self.assertEqual((status["controller"], status["active_route"], status["wans"]), ("offline", None, {}))
        for key in ("measurements","events"):
            self.assertEqual(c.get("/api/"+key).json()["items"], [])
        cmd = {"id":str(uuid4()),"kind":"verify-route"}
        self.assertEqual(c.post("/api/actions",json=cmd).status_code,401)
        self.assertEqual(c.post("/api/actions",headers=self.auth,json=cmd).status_code,503)
        self.assertEqual(c.post("/api/actions",headers=self.auth,json={**cmd,"kind":"select"}).status_code,422)
        self.assertEqual(c.post("/api/actions",headers={**self.auth,"Origin":"https://foreign.test"},json=cmd).status_code,403)
        self.assertEqual(c.get("/api/status",headers={"Host":"foreign.test"}).status_code,400)

    def test_revision_validation_and_persistence(self):
        c = self.client
        initial = c.get("/api/config").json()["requested"]
        self.assertEqual(initial["monitor"], asdict(Config()))
        self.assertEqual(initial["policy"], asdict(Policy()))
        incomplete = {**initial, "policy": {}}
        self.assertEqual(c.put("/api/config", json=incomplete, headers=self.auth).status_code, 422)
        for path, key, val in [("monitor","timeout",0),("policy","failures",True),
                               ("policy","hold_down",-1),("monitor","extra","shell")]:
            invalid = {**initial,path:{**initial[path],key:val}}
            self.assertEqual(c.put("/api/config",json=invalid,headers=self.auth).status_code,422)
        self.assertEqual(initial,c.get("/api/config").json()["requested"])
        initial["policy"]["recovery"]=7
        result=c.put("/api/config",json=initial,headers=self.auth)
        self.assertEqual(result.status_code,202)
        self.assertEqual(c.put("/api/config",json=initial,headers=self.auth).status_code,409)
        other=Store(self.dir/"netpilot.sqlite3",30)
        self.addCleanup(other.db.close)
        self.assertEqual(other.settings(),result.json())

    def test_replay_nulls_pagination_stale_and_bounds(self):
        for n in (1,1,2,4):
            self.store.ingest(fixture(n,age=25))
        c=self.client
        status=c.get("/api/status").json()
        self.assertTrue(status["stale"])
        self.assertIsNone(status["active_route"])
        self.assertIsNone(status["wans"]["primary"]["icmp"]["loss_percent"])
        first=c.get("/api/measurements?limit=2&wan=primary").json()
        second=c.get("/api/measurements",params={"cursor":first["next_cursor"],"wan":"primary"}).json()
        self.assertEqual([r["seq"] for r in first["items"]+second["items"]],[4,2,1])
        report=c.get("/api/reports").json()
        self.assertEqual((report["switches"],report["collection_gaps"]),(3,1))
        self.assertEqual(report["wans"]["backup"]["missing_rtt"],3)
        self.assertIsNone(report["wans"]["backup"]["mean_rtt_ms"])
        self.assertEqual(len(c.get("/api/events?kind=health").json()["items"]),6)
        for params in ({"limit":201},{"wan":"eth0"},{"cursor":0},{"start":"2020-01-01T00:00:00Z"},
                       {"end":"2020-01-01"},{"end":"0001-01-01T00:00:00Z"}):
            self.assertEqual(c.get("/api/measurements",params=params).status_code,422)

    def test_live_history_window_keeps_records_across_a_backward_clock_step(self):
        period = history_period(datetime.now(timezone.utc))
        for seq, age in enumerate((4, -6, 1), 1):
            frame = fixture(seq, age)
            if seq == 2:
                frame["event"].update(reason="requested_failback", new_route="primary", previous_route="backup")
            self.store.ingest(frame)
        report = self.client.get("/api/reports", params=period).json()
        self.assertEqual([w["samples"] for w in report["wans"].values()], [3, 3])
        events = self.client.get("/api/events", params={**period, "kind": "failback"}).json()
        self.assertEqual([r["seq"] for r in events["items"]], [2])

    def test_actions_are_idempotent_and_session_scoped(self):
        store=self.store
        cmd=Command(id=uuid4(),kind="request-failback")
        first=store.request(cmd,"unit",20)
        self.assertEqual(first,store.request(cmd,"unit",20))
        item=store.dispatch("unit")
        self.assertIsNone(store.dispatch("unit"))
        f=fixture()
        f["action"]=item
        f["event"].update(reason="request_ineligible", outcome="held")
        store.ingest(f)
        store.ingest(f)
        self.assertEqual(self.client.get(f"/api/actions/{cmd.id}").json()["outcome"],"rejected")
        old=Command(id=uuid4(),kind="verify-route")
        store.request(old,"unit",20)
        self.assertIsNone(store.dispatch("new"))
        self.assertEqual(store.action(str(old.id))["outcome"],"expired")

    def test_retention_and_atomic_storage_error(self):
        self.store.ingest(fixture(age=32*86400))
        self.store.prune()
        self.assertIsNone(self.store.latest())
        self.store.db.execute("CREATE TRIGGER fail BEFORE INSERT ON measurements BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.ingest(fixture())
        self.assertIsNone(self.store.latest())
        self.store.db.execute("PRAGMA query_only=ON")
        data=self.store.settings()
        result=self.client.put("/api/config",headers=self.auth,json=data)
        self.assertEqual(result.status_code,503)
        self.assertEqual(self.store.settings(),data)

    def test_one_writer(self):
        app=create_app(self.dir,endpoint=self.dir/"missing.sock")
        with self.assertRaises(BlockingIOError), TestClient(app,base_url="http://localhost"):
            pass


class BridgeTests(unittest.TestCase):
    def test_configuration_ack_and_retry(self):
        ctrl=SimpleNamespace(config=Config(),decisions=Decisions(Policy(),0),clock=lambda:5,emit=lambda e:None)
        b=Bridge(ctrl,{})
        b.publish({"event":"startup"})
        self.assertEqual(b.exchange({}),b.exchange({}))
        settings=dict(revision="one",monitor=asdict(Config(interval=3)),policy=asdict(Policy(recovery=9)))
        self.assertIsNone(b.exchange(dict(session=b.session,ack=0,settings=settings))["frame"])
        self.assertEqual(ctrl.config.interval,5)
        self.assertEqual(b.before_round().interval,3)
        self.assertEqual(ctrl.decisions.policy.recovery,9)
        self.assertEqual(ctrl.decisions.until,35)


class TransportTests(unittest.IsolatedAsyncioTestCase):
    async def test_clock_steps_and_repeated_configuration_preserve_controller_streaks(self):
        now = 100
        traces = []
        async def rpc(op, **kwargs):
            self.assertIn(op, ("peek", "read"))
            return dict(route="backup", revision=1)

        ctrl = Controller(Config(), Policy(), PATHS, rpc, traces.append, lambda: now)
        bridge = Bridge(ctrl, {})
        ctrl.emit = bridge.publish
        await ctrl.start()
        settings = dict(revision="trial", monitor=asdict(Config(interval=2, timeout=1)),
                        policy=asdict(Policy(auto_failback=False, hold_down=8)))
        decisions = ctrl.decisions
        for n in range(1, 10):
            now += 2
            bridge.exchange(dict(session=bridge.session, ack=n-1, settings=settings))
            config = bridge.before_round()
            r = record(n, now, "unknown" if n == 7 else "healthy")
            r["config"] = asdict(config)
            if n in (3, 5):
                r["completed_at"] = record(n, now-9)["completed_at"]
            if n == 8:
                now += 4  # expire genuine monotonic evidence at two intervals
            await bridge.round(r)
            self.assertIs(ctrl.decisions, decisions)
            self.assertEqual(traces[-1]["config_revision"], "trial")
            if n <= 6:
                self.assertEqual(traces[-1]["reset_reasons"], ["configuration_changed"] if n == 1 else [])
                self.assertEqual(traces[-1]["healthy_streak"], dict(primary=n, backup=n))
                self.assertEqual(traces[-1]["fresh_for_s"], 4)
        self.assertIn("primary.healthy_ended.unknown", traces[7]["reset_reasons"])
        self.assertEqual(traces[7]["good_after"], dict(primary=0, backup=7))
        self.assertEqual(traces[8]["reset_reasons"], ["invalid_measurement"])
        self.assertIn("stale", traces[8]["detail"])
        self.assertEqual(traces[9]["reset_reasons"], ["sequence_gap"])
        self.assertEqual(traces[9]["good_after"], dict(primary=1, backup=1))

    async def test_socket_replay_action_and_disconnect(self):
        """Exercise the real IPC code with a synthetic controller and temporary history."""
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        endpoint = directory / "worker.sock"
        ctrl = SimpleNamespace(config=Config(), decisions=Decisions(Policy(), 0),
                               clock=lambda: 5, emit=lambda e: None)
        bridge = Bridge(ctrl, {})
        service = Service(directory, 30, endpoint)
        self.addCleanup(service.store.db.close)

        async def wait_for(condition):
            async with asyncio.timeout(4):
                while not condition():
                    await asyncio.sleep(.02)

        def emit(n):
            frame = fixture(n)
            frame["event"].update(unhealthy_streak={"primary": 0, "backup": 0}, healthy_streak={"primary": 6, "backup": 7}, hold_remaining_s=0)
            if n != 2:
                frame["event"].update(reason="retain_route", outcome="held", previous_route="backup")
            bridge.record = frame["record"]
            for sample in bridge.record["wans"].values():
                sample["completed_mono"] = time.monotonic()
            if n == 1:
                bridge.record["wans"]["backup"]["completed_mono"] -= 11
            bridge.publish({**frame["event"], "round": n})

        emit(1)
        async with await asyncio.start_unix_server(bridge.handle, path=endpoint):
            collector = asyncio.create_task(service.collect())
            try:
                await wait_for(lambda: service.connected and not bridge.frames)
                self.assertTrue(service.status()["stale"])
                self.assertIsNone(service.status()["healthy_streak"])
                self.assertNotIn("completed_mono", service.status()["wans"]["primary"])
                bridge.before_round()
                cmd = Command(id=uuid4(), kind="verify-route")
                service.store.request(cmd, bridge.session, 10)
                await wait_for(lambda: bridge.action)
                bridge.executing, bridge.action = bridge.action, None
                emit(2)
                await wait_for(lambda: not bridge.frames)
                self.assertEqual(service.status()["active_route"], "backup")
                self.assertIsNone(service.status()["healthy_streak"])
                self.assertIsNone(service.status()["backup_qualified"])
                self.assertIsNone(service.status()["unhealthy_streak"])
                self.assertTrue(service.configuration()["applied"])
                self.assertEqual(service.store.action(str(cmd.id))["outcome"], "confirmed")
                bridge.owner.close()
                await wait_for(lambda: not service.connected)
                self.assertIsNone(service.status()["active_route"])
                emit(3)
                await wait_for(lambda: service.connected and not bridge.frames)
                self.assertEqual(service.status()["round"], 3)
                self.assertTrue(service.status()["backup_qualified"])
                self.assertEqual(service.status()["unhealthy_streak"]["primary"], 0)
                self.assertEqual(service.status()["policy"], asdict(ctrl.decisions.policy))
                self.assertEqual(service.status()["interval_s"], ctrl.config.interval)
                self.assertEqual(service.status()["healthy_streak"]["primary"], 6)
                self.assertEqual(service.status()["hold_remaining_s"], 0)
                self.assertEqual(service.store.db.execute("SELECT count(*) FROM measurements").fetchone()[0], 6)
            finally:
                collector.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await collector
