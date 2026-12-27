"""Synthetic parser/policy fixtures and local subprocess lifecycle tests. No WAN traffic."""
import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch

from backend.monitoring import cli, probes
from backend.monitoring.health import Config, DNS, Echo, HTTP, Measurement, Probe, Wan, classify


WAN = Wan("primary", "r-w1", "10.77.1.1", "10.77.1.2")
LAB = {"paths": [vars(WAN), vars(Wan("backup", "r-w2", "10.77.2.1", "10.77.2.2"))],
       "ping": "/usr/local/lib/netpilot/ping", "vip": "192.0.2.80", "fqdn": "app.netpilot.test."}


def baseline():
    return Measurement(Probe("ok"), Echo("ok", sent=5, received=5, mean_rtt_ms=1, loss_percent=0),
                       DNS("ok", answers=("192.0.2.80",), rcode="NOERROR"), HTTP("ok", code=200, body="primary"))


class PolicyTests(unittest.TestCase):
    def test_ping_measurement_validation(self):
        sample = "5 packets transmitted, 4 received, 20% packet loss\nrtt min/avg/max/mdev = 1.0/2.5/4.0/0.4 ms"
        echo = probes.parse_ping(0, sample, "")
        self.assertEqual((echo.received, echo.loss_percent, echo.mean_rtt_ms), (4, 20, 2.5))
        zero = probes.parse_ping(1, "5 packets transmitted, 0 received, 100% packet loss", "")
        self.assertEqual((zero.status, zero.loss_percent, zero.mean_rtt_ms), ("timeout", 100, None))
        for output in ("", "1 packets transmitted, 0 received", "5 packets transmitted, 6 received",
                       "5 packets transmitted, 1 received"):
            self.assertEqual(probes.parse_ping(0, output, "").status, "error")
        error = probes.parse_ping(2, "", "permission denied")
        self.assertEqual((error.status, error.loss_percent, error.mean_rtt_ms), ("error", None, None))

    def test_dns_and_http_protocol_outcomes(self):
        args = (LAB["fqdn"], LAB["vip"])
        good = ";; ->>HEADER<<- opcode: QUERY, status: NOERROR, id: 34\napp.netpilot.test. 0 IN A 192.0.2.80"
        self.assertEqual(probes.parse_dns(0, good, "", *args).status, "ok")
        for text, reason in [(good.replace("NOERROR", "SERVFAIL"), "servfail"),
                             (good.replace("192.0.2.80", "192.0.2.81"), "unexpected_answer")]:
            self.assertEqual(probes.parse_dns(0, text, "", *args).reason, reason)
        for rc, err, status in [(9, "timed out", "timeout"), (9, "connection refused", "failed"),
                                (9, "network is unreachable", "unreachable"), (1, "bad args", "error")]:
            self.assertEqual(probes.parse_dns(rc, "", err, *args).status, status)
        for rc, out, status in [(0, "primary\n\n200", "ok"), (0, "backup\n\n200", "failed"),
                                (0, "error\n503", "failed"), (28, "", "timeout"), (45, "", "error")]:
            self.assertEqual(probes.parse_http(rc, out, "", "primary").status, status)

    def test_classification_priority_and_boundaries(self):
        c = Config()
        m = baseline()
        self.assertEqual(classify(m, c), ("healthy", []))
        for key, boundary in (("loss_percent", 20), ("mean_rtt_ms", 150)):
            for value, state in [(boundary - .01, "healthy"), (boundary, "degraded"), (boundary + .01, "degraded")]:
                self.assertEqual(classify(replace(m, icmp=replace(m.icmp, **{key: value})), c)[0], state)
        down = Measurement(m.route, Echo("timeout", "no_replies"), DNS("timeout", "timeout"),
                           HTTP("unreachable", "network_unreachable"))
        self.assertEqual(classify(down, c)[0], "down")
        self.assertEqual(classify(replace(down, http=HTTP("failed", "refused")), c)[0], "degraded")
        self.assertEqual(classify(replace(down, dns=DNS("missing", "round_deadline")), c)[0], "unknown")
        self.assertEqual(classify(replace(m, route=Probe("unreachable", "kernel_unreachable")), c)[0], "down")
        self.assertEqual(classify(m, c, age_seconds=10.01)[0], "unknown")

    def test_config_rejects_invalid_values(self):
        for key, value in [("interval", float("nan")), ("interval", -.5), ("timeout", 0), ("timeout", 1.5),
                           ("loss_percent", 101), ("loss_percent", 0), ("latency_ms", float("inf"))]:
            with self.assertRaises(ValueError):
                Config(**{key: value})

    def test_route_must_be_direct_and_source_specific(self):
        good = {"dst": WAN.target, "from": WAN.source, "dev": WAN.interface}
        self.assertEqual(probes.parse_route(0, json.dumps([good]), "", WAN).status, "ok")
        for change in [dict(dev="r-w2"), {"from": "10.77.2.1"}, dict(gateway="10.77.2.2")]:
            self.assertEqual(probes.parse_route(0, json.dumps([{**good, **change}]), "", WAN).status, "error")


class EngineTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_ping_failure_preserves_independent_dns_and_http(self):
        async def fixture(argv):
            if argv[0] == "/usr/sbin/ip":
                return 0, json.dumps([{"dev": WAN.interface, "from": WAN.source, "dst": WAN.target}]), ""
            self.assertIn(WAN.source, argv)
            if argv[0] == LAB["ping"]:
                self.assertIn(WAN.target, argv)
                raise FileNotFoundError(2, "ping absent")
            if argv[0] == "/usr/bin/dig":
                self.assertIn("@" + WAN.target, argv)
                return 0, ";; status: NOERROR,\napp.netpilot.test. 0 IN A 192.0.2.80", ""
            self.assertEqual(argv[-1], "http://10.77.1.2:8080/health.txt")
            return 0, "primary\n\n200", ""

        with patch.object(probes, "execute", fixture):
            m = await probes.measure(WAN, Config(), LAB, asyncio.get_running_loop().time() + 1)
        self.assertEqual(classify(m, Config()), ("unknown", ["icmp.launch_failed_2"]))
        self.assertIsNone(m.icmp.loss_percent)
        self.assertEqual((m.dns.status, m.http.status), ("ok", "ok"))

    async def test_mismatch_suppresses_all_packets(self):
        with patch.object(probes, "execute", AsyncMock(return_value=(0, '[{"dev":"r-w2"}]', ""))) as call:
            m = await probes.measure(WAN, Config(), LAB, asyncio.get_running_loop().time() + 1)
        self.assertEqual(call.await_count, 1)
        self.assertEqual(classify(m, Config())[0], "unknown")
        self.assertEqual((m.icmp.sent, m.icmp.loss_percent, m.dns.status), (None, None, "missing"))

    async def test_watchdog_and_launch_failure(self):
        deadline = asyncio.get_running_loop().time() + .15
        r = await probes.bounded([sys.executable, "-c", "import time; time.sleep(30)"], None, Echo, deadline)
        self.assertEqual((r.status, r.reason, r.sent), ("missing", "round_deadline", None))
        r = await probes.bounded(["/absent/netpilot-ping"], None, Echo, deadline + 1)
        self.assertEqual((r.status, r.loss_percent), ("error", None))

    async def test_cancellation_reaps_real_child(self):
        orig = asyncio.create_subprocess_exec
        started = asyncio.Event()
        children = []

        async def launch(*a, **kw):
            p = await orig(*a, **kw)
            children.append(p)
            started.set()
            return p

        with patch.object(asyncio, "create_subprocess_exec", launch):
            t = asyncio.create_task(probes.execute([sys.executable, "-c", "import time; time.sleep(30)"]))
            await asyncio.wait_for(started.wait(), 2)
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(t, 2)
        self.assertFalse(Path(f"/proc/{children[0].pid}").exists())

    async def test_controller_timing_encloses_both_paths_with_or_without_api(self):
        with patch.object(cli, "measure", return_value=baseline()):
            for extra in ({}, {"actuator_fd": 7}, {"actuator_fd": 7, "api_fd": 8}):
                results = []
                await cli.stream(Config(), 1, {**LAB, **extra}, results.append)
                r = results[0]
                for w in r["wans"].values():
                    if extra:
                        self.assertLessEqual(r["started_mono"], w["started_mono"])
                        self.assertLessEqual(w["started_mono"], w["completed_mono"])
                        self.assertLessEqual(w["completed_mono"], r["completed_mono"])
                    else:
                        self.assertNotIn("completed_mono", w)
                        self.assertNotIn("completed_mono", r)

    async def test_no_overlapping_rounds_and_independent_transitions(self):
        c = Config(interval=.25)
        calls = {"primary": 0, "backup": 0}
        busy = set()
        results = []

        async def slow(wan, *_):
            self.assertNotIn(wan.name, busy)
            busy.add(wan.name)
            await asyncio.sleep(.28)
            busy.remove(wan.name)
            calls[wan.name] += 1
            m = baseline()
            if wan.name == "primary" and calls[wan.name] == 2:
                m.dns = DNS("failed", "refused")
            return m

        with patch.object(cli, "measure", slow):
            await asyncio.wait_for(cli.stream(c, 3, LAB, results.append), 3)
        self.assertEqual([r["round"] for r in results], [1, 2, 3])
        self.assertEqual(results[-1]["wans"]["primary"]["transition"], {"from": "degraded", "to": "healthy"})
        self.assertIsNone(results[-1]["wans"]["backup"]["transition"])
        self.assertEqual(calls, {"primary": 3, "backup": 3})

    async def test_sigterm_cancels_inflight_round(self):
        import signal
        ended = asyncio.Event()

        async def wait(*_):
            asyncio.get_running_loop().call_soon(os.kill, os.getpid(), signal.SIGTERM)
            try:
                await asyncio.sleep(30)
            finally:
                ended.set()

        with patch.object(cli, "measure", wait):
            await asyncio.wait_for(cli.run(Config(), None, LAB), 2)
        self.assertTrue(ended.is_set())
