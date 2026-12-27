"""Synthetic decision records, actual IPC and local lock tests. No network mutations."""
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from controller.cli import Channel, Controller
from controller.policy import Decisions, Policy, validate
from monitoring.health import Config
from lab import netpilot_lab as lab


PATHS = list(lab.monitor_context({"namespaces": {lab.ROUTER: [0, 1]}})["paths"])


def record(seq, ts, primary="healthy", backup="healthy"):
    stamp = datetime.fromtimestamp(ts, timezone.utc).isoformat()
    wans = {}
    for path, state in zip(PATHS, (primary, backup)):
        echo = dict(status="ok", sent=5, received=5, loss_percent=0, mean_rtt_ms=1)
        dns = dict(status="ok", answers=[lab.VIP], rcode="NOERROR")
        http = dict(status="ok", code=200, body=path["name"])
        if state == "degraded":
            echo["mean_rtt_ms"] = 250
        if state == "down":
            echo.update(status="timeout", received=0, loss_percent=100, mean_rtt_ms=None)
            dns, http = dict(status="timeout"), dict(status="timeout")
        if state == "unknown":
            echo = dict(status="error", reason="launch_failed")
        wans[path["name"]] = dict(**path, started_at=stamp, completed_at=stamp,
                                  started_mono=ts, completed_mono=ts, route={"status": "ok"},
                                  icmp=echo, dns=dns, http=http, state=state)
    return dict(round=seq, config=asdict(Config()), euid=65534, started_at=stamp, completed_at=stamp,
                started_mono=ts, completed_mono=ts, wans=wans)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.d = Decisions(Policy(), 0)

    def step(self, p, b="healthy", *, active="primary", manual=False, now=40):
        return self.d.evaluate(active, {"primary": p, "backup": b}, now, manual)

    def test_primary_baseline_temporary_and_flapping(self):
        for p in ["healthy"] * 6 + ["down", "degraded", "healthy"] * 4:
            self.assertIsNone(self.step(p)[0])

    def test_sustained_failures_and_eligible_alternate(self):
        for state in ("down", "degraded"):
            self.d.restart(0)
            for i in range(3):
                target, _ = self.step(state)
                self.assertEqual(target, "backup" if i == 2 else None)
        self.d = Decisions(Policy(degraded_unhealthy=False), 0)
        for _ in range(5):
            self.assertIsNone(self.step("degraded")[0])

    def test_unavailable_and_unknown_break_streaks(self):
        for p,b in [("down","down"),("unknown","down"),("down","unknown"),("down","degraded")]*4:
            self.assertIsNone(self.step(p,b)[0])
        for p in ("down","down","unknown","down","down"):
            self.assertIsNone(self.step(p)[0])

    def test_recovery_resets_hold_and_manual_eligibility(self):
        self.d = Decisions(Policy(auto_failback=False), 0)
        for _ in range(5):
            self.assertIsNone(self.step("healthy", active="backup", manual=True)[0])
        self.step("degraded", active="backup")
        for _ in range(6):
            self.assertIsNone(self.step("healthy", active="backup")[0])
        self.assertEqual(self.step("healthy", active="backup", manual=True, now=29)[1], "hold_down")
        self.assertEqual(self.step("healthy", active="backup", manual=True, now=30)[0], "primary")
        self.d = Decisions(Policy(), 0)
        for _ in range(5):
            self.assertIsNone(self.step("healthy", active="backup")[0])
        self.assertEqual(self.step("healthy", active="backup")[0], "primary")

    def test_alternate_needs_its_own_consecutive_healthy_streak(self):
        self.d = Decisions(Policy(failures=2, eligible=4), 0)
        for standby in ("down", "healthy", "healthy", "unknown", "healthy", "healthy", "healthy"):
            self.assertIsNone(self.step("down", standby)[0])
        self.assertEqual(self.step("down")[0], "backup")

    def test_auto_off_still_protects_failed_backup(self):
        self.d = Decisions(Policy(auto_failback=False), 0)
        for _ in range(3):
            target, reason = self.step("healthy", "down", active="backup")
        self.assertEqual((target, reason), ("primary", "active_unhealthy"))

    def test_invalid_config_and_evidence(self):
        for kw in ({"failures": 0}, {"hold_down": float("nan")}, {"eligible": 1.2}, {"recovery": -1}):
            with self.assertRaises(ValueError):
                Policy(**kw)
        r = record(1, 10)
        for wall in (9, 20):
            with self.assertRaises(ValueError):
                validate(r, Config(), PATHS, wall)
        for key, value in (("state", "down"), ("interface", "r-w2"), ("icmp", {"status": "ok"}),
                           ("dns", {"status": "ok", "answers": [], "rcode": "NOERROR"})):
            r = record(1, 10)
            r["wans"]["primary"][key] = value
            with self.assertRaises(ValueError):
                validate(r, Config(), PATHS, 10)


class ControllerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.t, self.seq, self.rev = 10, 0, 0
        self.route = "primary"
        self.calls, self.events = [], []
        self.fail_selection = False

        async def rpc(op, **fields):
            if op == "select":
                self.calls.append(fields)
                if not self.fail_selection:
                    self.route = fields["target"]
                self.rev += 1
            return dict(route=self.route, revision=self.rev, outcome="failed" if self.fail_selection else "verified")

        self.c = Controller(Config(), Policy(hold_down=0), PATHS, rpc, self.events.append,
                            lambda: self.t)
        await self.c.start()

    async def step(self, state):
        self.seq += 1
        self.t += 5
        await self.c.round(record(self.seq, self.t, state))
        return self.events[-1]

    async def test_only_one_verified_change_and_external_reconciliation(self):
        for _ in range(5):
            await self.step("down")
        self.assertEqual(len(self.calls), 1)
        changed = next(e for e in self.events if e["outcome"] == "verified")
        self.assertEqual((changed["previous_route"], changed["new_route"]), ("primary", "backup"))
        self.assertEqual(changed["connectivity"], "unverified")
        self.rev += 1
        self.route = "primary"
        self.assertEqual((await self.step("down"))["reason"], "route_resynchronized")
        self.assertIsNone((await self.step("down"))["target"])

    async def test_invalid_duplicate_and_gap_restart_qualification(self):
        await self.step("down")
        await self.step("down")
        await self.c.round(record(2, self.t, "down"))
        self.assertEqual(self.events[-1]["reason"], "invalid_measurement")
        await self.step("unknown")
        self.seq += 5
        await self.step("down")
        self.assertEqual(self.calls, [])

    async def test_one_stale_wan_invalidates_the_whole_action(self):
        await self.step("down")
        await self.step("down")
        r = record(3, self.t + 5, "down")
        self.t += 5
        r["wans"]["backup"]["completed_at"] = record(3, self.t - 11)["completed_at"]
        r["wans"]["backup"]["completed_mono"] = self.t - 11
        await self.c.round(r)
        self.assertEqual(self.events[-1]["reason"], "invalid_measurement")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.c.decisions.bad["primary"], 0)

    async def test_utc_steps_do_not_interrupt_recovery_or_extend_actuator_deadline(self):
        self.route = "backup"
        self.c.decisions.policy = Policy(hold_down=8, auto_failback=False)
        await self.c.start()
        for seq, jump in enumerate((0, 0, -9.2, 6, 0, -6, 0), 1):
            self.t += 5
            r = record(seq, self.t)
            # UTC can step during measurement or between two otherwise ordered rounds.
            for part in (r, *r["wans"].values()):
                part["completed_at"] = record(seq, self.t + jump)["completed_at"]
            await self.c.round(r, request=seq == 7)
            self.assertEqual(self.events[-1].get("healthy_streak", {}).get("primary"), seq)
        self.assertEqual(self.events[-1]["reason"], "requested_failback")
        self.assertEqual(self.calls, [dict(expected="backup", target="primary", revision=0, deadline=self.t+4)])

    async def test_invalid_monotonic_evidence_fails_closed_despite_current_utc(self):
        for key, value in (("completed_mono", float("nan")), ("started_mono", True),
                           ("completed_mono", self.t+1), ("started_mono", self.t-10),
                           ("completed_at", "bad")):
            with self.subTest(key=key, value=value):
                r = record(1, self.t)
                r[key] = value
                await self.c.round(r)
                self.assertEqual(self.events[-1]["reason"], "invalid_measurement")
        self.assertEqual(self.calls, [])

    async def test_oldest_path_caps_actuator_and_true_monotonic_gap_resets(self):
        self.c.config = Config(interval=2, timeout=1)
        for seq, t in enumerate((12, 14, 22, 24, 26), 1):
            self.t = t
            r = record(seq, t, "down")
            r["config"] = asdict(self.c.config)
            r["started_mono"] = t - 2
            r["wans"]["backup"].update(started_mono=t-2, completed_mono=t-2)
            await self.c.round(r)
            if seq == 3:
                self.assertEqual(self.events[-1]["reset_reason"], "time_gap")
                self.assertEqual(self.events[-1]["unhealthy_streak"]["primary"], 1)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0]["deadline"], 28)

    async def test_bounded_failures_never_report_success(self):
        self.fail_selection = True
        for _ in range(12):
            e = await self.step("down")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(e["reason"], "action_attempts_exhausted")
        self.assertFalse(any(e["outcome"] == "verified" for e in self.events))

    async def test_lost_ack_is_uncertain(self):
        await self.step("down")
        await self.step("down")
        read = self.c.rpc
        async def lost(op, **kw):
            if op == "select":
                raise TimeoutError("acknowledgement lost")
            return await read(op, **kw)
        self.c.rpc = lost
        with self.assertRaises(TimeoutError):
            await self.step("down")
        self.assertIsNone(self.events[-1]["new_route"])
        self.assertEqual(self.events[-1]["outcome"], "uncertain")

    async def test_cancel_blocked_ipc(self):
        a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with a, b:
            try:
                b.send(b"test")
                a.recv(4)
            except PermissionError:
                self.skipTest("Sandbox blocks Unix socket I/O; run this integration check in WSL")
            b.setblocking(False)
            task = asyncio.create_task(Channel(a)("peek"))
            await asyncio.wait_for(asyncio.get_running_loop().sock_recv(b, 1024), 1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task


class ActuatorTests(unittest.TestCase):
    def test_exclusive_lease_released_on_exit(self):
        with tempfile.TemporaryDirectory() as d, patch.object(lab, "RUN", Path(d)):
            with lab.controller_lease(), self.assertRaisesRegex(lab.LabError, "already owns"):
                with lab.controller_lease():
                    self.fail()
            with lab.controller_lease():
                pass

    def test_compare_swap_expiry_and_reconcile_after_write(self):
        state = dict(route_revision=2)
        msg = dict(op="select", expected="primary", target="backup", revision=1, deadline=12)
        with patch.object(lab, "verified_route", return_value=("primary", {})) as read, \
             patch.object(lab, "verify_config"), patch.object(lab, "check_links"), patch.object(lab, "save"), \
             patch.object(lab.time, "monotonic", return_value=10), patch.object(lab, "select_wan") as write:
            self.assertEqual(lab.controller_transaction(state, msg)["outcome"], "conflict")
            msg.update(revision=2, deadline=9)
            with self.assertRaisesRegex(lab.LabError, "Expired"):
                lab.controller_transaction(state, msg)
            write.assert_not_called()
            msg.update(deadline=12)
            read.side_effect = [("primary", {}), ("backup", {"dev":"r-w2"})]
            write.side_effect = lab.LabError("readback interrupted")
            result = lab.controller_transaction(state, msg)
            self.assertEqual((result["outcome"], result["route"]), ("reconciled", "backup"))
            write.assert_called_once_with("backup")
