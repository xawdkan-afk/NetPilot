"""Unprivileged policy and lifecycle regression tests. No namespace changes."""
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from lab import netpilot_lab as lab


class PhaseOne(unittest.TestCase):
    def setUp(self):
        # The real helper reads PID 1 as root. Use our own initial namespace for this unit fixture.
        real_ident = lab.ident

        def fixture_ident(path):
            if path == Path("/proc/1/ns/net"):
                path = Path("/proc/self/ns/net")
            return real_ident(path)

        self.enterContext(patch.object(lab, "ident", fixture_ident))

    def test_route_inventory_under_either_default(self):
        for wan, (_, dev, _, _, gw) in lab.WANS.items():
            table = lab.expected_routes(lab.ROUTER, wan)
            self.assertIn(("default", "unicast", gw, dev), table)
            self.assertEqual(len(table), 6)
            for i in (1, 2):
                self.assertIn((f"10.77.{i}.0/24", "unreachable", None, None), table)
                self.assertIn((f"10.77.{i}.0/30", "unicast", None, f"r-w{i}"), table)
        for ns, _, edge, source, _ in lab.WANS.values():
            self.assertIn(("10.77.0.0/30", "unicast", source, edge), lab.expected_routes(ns, "primary"))

    def test_unowned_handle_rejected_before_mutation(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(lab, "HANDLES", Path(tmp)), \
                patch.object(lab, "load", return_value=None), patch.object(lab, "run") as launch:
            (Path(tmp) / lab.CLIENT).touch()
            for operation in (lab.setup, lambda: lab.cleanup(None)):
                with self.assertRaisesRegex(lab.LabError, "Unowned namespace"):
                    operation()
            launch.assert_not_called()

    def test_namespace_identity_and_initial_namespace_guard(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(lab, "HANDLES", Path(tmp)):
            p = Path(tmp) / lab.CLIENT
            p.touch()
            state = {"namespaces": {lab.CLIENT: lab.ident(p)}}
            lab.handles(state)
            state["namespaces"][lab.CLIENT][1] += 1
            with self.assertRaisesRegex(lab.LabError, "identity conflict"):
                lab.handles(state)
            p.unlink()
            p.symlink_to("/proc/self/ns/net")
            state["namespaces"][lab.CLIENT] = lab.ident(p)
            with self.assertRaisesRegex(lab.LabError, "identity conflict"):
                lab.handles(state)

    def test_wrong_interface_blocks_cleanup(self):
        state = {"namespaces": {lab.CLIENT: [1, 1]}, "links": {lab.CLIENT: {}}}
        with patch.object(lab, "handles"), patch.object(lab, "link_info", return_value={"lo": {}, "eth0": {}}), \
                patch.object(lab, "run") as launch:
            with self.assertRaisesRegex(lab.LabError, "Unexpected interfaces"):
                lab.cleanup(state)
            launch.assert_not_called()

    def test_unrecorded_process_blocks_cleanup(self):
        state = {"namespaces": {lab.CLIENT: [1, 1]}, "workers": {}}
        with patch.object(lab, "run", return_value=subprocess.CompletedProcess([], 0, "123\n", "")):
            with self.assertRaisesRegex(lab.LabError, "Unexpected namespace users"):
                lab.known_users(state)

    def test_unowned_netem_refused(self):
        value = '[{"kind":"netem","handle":"10:","root":true}]'
        with patch.object(lab, "run", return_value=subprocess.CompletedProcess([], 0, value, "")), \
                patch.object(lab, "save") as save:
            with self.assertRaisesRegex(lab.LabError, "Unowned"):
                lab.fault({"faults": {}}, "primary", 0, 0)
            save.assert_not_called()

    def test_invalid_profiles_never_launch_commands(self):
        with patch.object(lab, "run") as launch:
            for delay, loss in ((-1, 0), (2001, 0), (0, 101), (0, float("nan")), (0, -1)):
                with self.assertRaises(lab.LabError):
                    lab.fault({}, "backup", delay, loss)
            launch.assert_not_called()

    def test_independent_http_destination_and_dns_result(self):
        for target in ("client", "backup"):
            ns, src, dest, wan = (lab.CLIENT, "10.77.0.2", lab.VIP, "primary") if target == "client" else (
                lab.ROUTER, "10.77.2.1", "10.77.2.2", "backup")
            replies = [subprocess.CompletedProcess([], 0, lab.VIP + "\n", ""),
                       subprocess.CompletedProcess([], 0, wan + "\n\n200", "")]
            with patch.object(lab, "run", side_effect=replies) as launch:
                self.assertEqual(lab.services(ns, src, dest, wan)["http_body"], wan)
                dns, http = [c.args for c in launch.call_args_list]
                self.assertIn("@" + dest, dns)
                self.assertIn(f"http://{dest}:8080/health.txt", http)
                for argv in (dns, http):
                    self.assertIn("--reuid=65534", argv)
                    self.assertIn(src, argv)

    def test_probe_route_mismatch_rejected(self):
        with patch.object(lab, "rows", return_value=[{"dev": "r-w2"}]):
            with self.assertRaisesRegex(lab.LabError, "Independent route"):
                lab.probe_context("primary")

    def test_plain_iputils_copy_launches_and_is_used_by_the_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "ping"
            lab.run("/usr/bin/install", "-m", "0755", "/usr/bin/ping", str(copy))
            with patch.object(lab, "PING", copy), patch.object(lab, "trusted"):
                # Only the administrator ownership check is stubbed for this temporary copy.
                lab.verify_ping()
                self.assertIn("iputils", lab.run("/usr/bin/setpriv", "--no-new-privs", str(copy), "-V").stdout)
                context = (lab.CLIENT, "10.77.0.2", lab.VIP, "primary")
                with patch.object(lab, "probe_context", return_value=context), patch.object(lab, "run") as run:
                    run.return_value = subprocess.CompletedProcess([], 1, "2 packets transmitted, 0 received", "")
                    lab.sample("client", 2)
                    argv = run.call_args.args
                    self.assertIn("--bounding-set=-all", argv)
                    self.assertIn("--reuid=65534", argv)
                    self.assertIn(str(copy), argv)
                with patch.object(os, "listxattr", return_value=["security.capability"]):
                    with self.assertRaisesRegex(lab.LabError, "no file capabilities"):
                        lab.verify_ping()

    def test_execution_failure_is_distinct_from_packet_loss(self):
        context = (lab.CLIENT, "10.77.0.2", lab.VIP, "primary")
        loss = subprocess.CompletedProcess([], 1, "2 packets transmitted, 0 received, 100% packet loss", "")
        with patch.object(lab, "probe_context", return_value=context), patch.object(lab, "run", return_value=loss):
            result = lab.sample("client", 2)
            self.assertEqual(result["received"], 0)
            self.assertIsNone(result["mean_rtt_ms"])
            loss.returncode = 2
            with self.assertRaisesRegex(lab.LabError, "execution error"):
                lab.sample("client", 2)

    def test_live_pid_identity_detects_reuse(self):
        record = lab.proc_record(os.getpid())
        self.assertTrue(lab.living(record))
        self.assertFalse(lab.living({**record, "start": record["start"] - 1}))

    def test_startup_commands_drop_privileges_before_service(self):
        for wan, (ns, _, _, _, _) in lab.WANS.items():
            for service in ("http", "dns"):
                args = lab.service_command(wan, service)
                self.assertIn("--net=" + str(lab.HANDLES / ns), args)
                self.assertLess(args.index("--no-new-privs"), args.index(
                    lab.DNS if service == "dns" else "/usr/bin/python3"))
                self.assertIn("--bounding-set=-all", args)
            self.assertIn("--no-resolv", lab.service_command(wan, "dns"))

    def test_setup_failure_attempts_rollback_with_ownership_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "run"
            with patch.object(lab, "RUN", runtime), patch.object(lab, "STATE", runtime / "state.json"), \
                    patch.object(lab, "HANDLES", Path(tmp)), patch.object(lab, "host_snapshot", return_value="fixture"), \
                    patch.object(lab, "run", side_effect=lab.LabError("fixture failure")), \
                    patch.object(lab, "cleanup") as cleanup:
                with self.assertRaisesRegex(lab.LabError, "fixture failure"):
                    lab.setup()
                state, = cleanup.call_args.args
                self.assertEqual(state["namespaces"], {})
                self.assertEqual(state["intent"], "create np-client")
                self.assertEqual(state["phase"], "building")

    @unittest.skipUnless(Path(lab.DNS).is_file(), "dnsmasq-base is absent")
    def test_dnsmasq_accepts_both_real_service_configurations(self):
        for wan in lab.WANS:
            argv = lab.service_command(wan, "dns")
            lab.run(*argv[argv.index(lab.DNS):], "--test")

    def test_http_handler_serves_only_the_wan_fixture(self):
        # Exercise the actual HTTP parser and response writer using memory streams.
        for wan in lab.WANS:
            for path, expected_status in (("/health.txt", 200), ("/", 404)):
                response = bytearray()
                request = io.BytesIO(f"GET {path} HTTP/1.0\r\n\r\n".encode())
                connection = SimpleNamespace(makefile=lambda *args: request, sendall=response.extend)
                lab.Health(connection, ("127.0.0.1", 12345), SimpleNamespace(wan=wan))
                self.assertIn(f"HTTP/1.0 {expected_status}".encode(), response)
                if expected_status == 200:
                    self.assertTrue(response.endswith(b"\r\n\r\n" + wan.encode() + b"\n"))
