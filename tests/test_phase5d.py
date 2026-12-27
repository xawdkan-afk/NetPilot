"""Local-only simulation tests. The privileged operations are replaced by test doubles."""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from test_phase4 import fixture, Bridge, Controller, Config, Policy, record, PATHS
from backend.api.app import create_app
from backend.api.storage import Store, SCHEMA
from lab import netpilot_lab as lab

PROFILE = dict(wan="primary", delay_ms=250, loss_percent=0, revision=0)


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(faults={}, controller={"simulation": True})
        self.msg = dict(op="simulation", profile=PROFILE, deadline=time.monotonic()+5)
        for name in ("check_links", "verify_config", "qdisc", "save", "run"):
            setattr(self, name, self.enterContext(patch.object(lab, name)))
        self.qdisc.return_value = {"kind": "noqueue"}

    def test_no_opt_in_or_invalid_fields(self):
        with self.assertRaises(lab.LabError):
            lab.controller_transaction({"controller": {}}, self.msg)
        for extra in [dict(wan="eth0"), dict(wan="all"), dict(delay_ms=2001),
                      dict(loss_percent=-1), dict(delay_ms=True), dict(loss_percent=1.5),
                      dict(interface="w1-edge"), dict(namespace="np-client")]:
            with self.subTest(extra=extra), self.assertRaises(lab.LabError):
                lab.controller_transaction(self.state, {**self.msg, "profile": {**PROFILE, **extra}})
        with self.assertRaises(lab.LabError):
            lab.controller_transaction(self.state, {**self.msg, "deadline": time.monotonic()-1})
        self.run.assert_not_called()

    def test_scoped_mutations_and_revision(self):
        reply = lab.controller_transaction(self.state, self.msg)
        self.assertEqual(reply["outcome"], "confirmed")
        self.assertEqual(reply["simulation"]["profiles"]["primary"]["delay_ms"], 250)
        self.run.assert_called_once_with(*lab.inside(lab.W1, lab.TC, "qdisc", "add", "dev", "w1-edge",
                                                    "root", "handle", "10:", "netem", "delay", "250ms", "loss", "0%"))
        self.assertEqual(lab.controller_transaction(self.state, self.msg)["outcome"], "rejected")
        self.qdisc.return_value = {"kind": "netem"}
        reset = {**PROFILE, "revision": 1, "wan": "all", "delay_ms": 0}
        result = lab.controller_transaction(self.state, {**self.msg, "profile": reset})
        self.assertEqual(result["simulation"]["profiles"]["primary"]["delay_ms"], 0)
        self.assertEqual(self.state["faults"], {})

    def test_failed_command_leaves_journal_and_disables_simulation(self):
        self.run.side_effect = lab.LabError("tc failed")
        with self.assertRaises(lab.LabError):
            lab.controller_transaction(self.state, self.msg)
        self.assertTrue(self.state["faults"]["primary"]["pending"])
        with self.assertRaises(lab.LabError):
            lab.controller_transaction(self.state, {"op": "simulation"})


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        app = create_app(self.path, endpoint=self.path/"absent")
        self.client = self.enterContext(TestClient(app, base_url="http://127.0.0.1:5173"))
        self.svc = app.state.service
        self.auth = {"Authorization": "Bearer "+app.state.token, "Origin": "http://127.0.0.1:5173",
                     "X-NetPilot-Session": "unit"}
        self.cmd = dict(id=str(uuid4()), kind="simulate", profile=PROFILE)

    def post(self, cmd=None, headers=None):
        return self.client.post("/api/actions", json=cmd or self.cmd, headers=headers or self.auth)

    def test_token_origin_and_strict_schema(self):
        self.assertEqual(self.client.get("/api/operator").status_code, 401)
        self.assertEqual(self.client.get("/api/operator", headers=self.auth).status_code, 200)
        self.assertEqual(self.post(headers={"Authorization": "Bearer wrong"}).status_code, 401)
        self.assertEqual(self.post(headers={**self.auth, "Origin":"http://localhost:5173"}).status_code, 403)
        for fields in [dict(wan="host"), dict(loss_percent=101), dict(delay_ms=-1), dict(delay_ms=True),
                       dict(delay_ms="10"), dict(wan="all"), dict(argv=[])]:
            self.assertEqual(self.post({**self.cmd, "profile": {**PROFILE, **fields}}).status_code, 422)
        self.assertEqual(self.post({**self.cmd, "kind":"verify-route"}).status_code, 422)
        self.assertEqual(self.post().status_code, 503)

    def test_revisions_conflicts_and_real_storage(self):
        frame = fixture()
        self.svc.store.ingest(frame)
        state = dict(stale=False, active_route="primary", session="unit", simulation={"revision":0},
                     pending_action=None)
        with patch.object(self.svc, "status", return_value=state):
            self.assertEqual(self.post(headers={**self.auth,"X-NetPilot-Session":"old"}).status_code,409)
            self.assertEqual(self.post().status_code,202)
            self.assertEqual(self.post().status_code,200)
            self.assertEqual(self.post({**self.cmd,"profile":{**PROFILE,"delay_ms":1}}).status_code,409)
            self.assertEqual(self.post(dict(id=str(uuid4()),kind="verify-route")).status_code,409)
        store = self.svc.store
        action = store.dispatch("unit")
        self.assertEqual(action["profile"], PROFILE)
        self.assertIsNone(store.dispatch("unit"))
        action["simulation_result"] = dict(outcome="failed",detail="qdisc conflict")
        store.ingest({**fixture(2),"action":action})
        self.assertEqual(store.action(action["id"])["outcome"], "failed")
        kinds = [e["kind"] for e in self.client.get("/api/events").json()["items"]]
        self.assertIn("operator_requested", kinds)
        self.assertIn("operator_result", kinds)

    def test_version_one_migration(self):
        path = self.path/"old.db"
        db = sqlite3.connect(path)
        db.executescript(SCHEMA)
        db.execute("INSERT INTO actions VALUES('x','s','verify-route','2026-01-01',1,'confirmed',NULL)")
        db.commit()
        db.close()
        with patch.object(Store, "prune"):
            store = Store(path, 30)
        self.addCleanup(store.db.close)
        self.assertEqual(store.action("x")["outcome"], "confirmed")
        self.assertIsNone(store.action("x")["profile"])


class ControllerTests(unittest.IsolatedAsyncioTestCase):
    async def test_simulation_runs_after_decision_and_lost_ack_is_uncertain(self):
        calls = []
        async def rpc(op, **fields):
            calls.append(op)
            if op == "simulation":
                raise ConnectionError("lost acknowledgement")
            return dict(route="primary", revision=0)
        ctrl = Controller(Config(), Policy(), PATHS, rpc, lambda _:None, lambda:10)
        bridge = Bridge(ctrl, {"simulation":True})
        ctrl.emit = bridge.publish
        await ctrl.start()
        cmd = dict(id=str(uuid4()), kind="simulate", profile=PROFILE, expires=time.time()+20)
        with self.assertRaises(ValueError):
            bridge.exchange(dict(session=bridge.session,action={**cmd,"profile":{**PROFILE,"wan":"lo"}}))
        bridge.exchange(dict(session=bridge.session,action=cmd))
        with self.assertRaises(ConnectionError):
            await bridge.round(record(1,10))
        self.assertEqual(calls, ["peek","read","simulation"])
        self.assertIsNone(bridge.frames[-1]["simulation"])
        self.assertNotIn("simulation_result", bridge.frames[-1]["action"])

    async def test_manual_advisory_and_processing_round_recheck(self):
        async def rpc(op, **fields):
            self.assertNotEqual(op, "select")
            return dict(route="backup",revision=1)
        ctrl = Controller(Config(), Policy(auto_failback=False,hold_down=0), PATHS, rpc, lambda _:None, lambda:10)
        b = Bridge(ctrl,{})
        ctrl.emit=b.publish
        await ctrl.start()
        for n in range(1,7):
            await b.round(record(n, 8+n/5))
            self.assertEqual(b.frames[-1]["failback_block"] is None,n==6)
        b.action=dict(kind="request-failback",expires=time.time()+5)
        await b.round(record(7,10,"down"))
        self.assertEqual(b.frames[-1]["event"]["reason"],"request_ineligible")
