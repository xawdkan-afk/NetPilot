"""Teardown and inventory tests. No real namespaces, subprocesses or sudo."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import phase5d_browser as trial
import phase5e_diagnose as diagnostic
from phase5e_diagnose import lab


class RecoveryTests(unittest.TestCase):
    def test_delayed_wan_peer_stops_cleanup_until_inventory_matches(self):
        # Model kernel peer teardown after the WAN handle is gone. No real ip calls.
        root = Path(self.enterContext(TemporaryDirectory()))
        runtime = root / "runtime"
        runtime.mkdir()
        self.enterContext(patch.object(lab, "RUN", runtime))
        self.enterContext(patch.object(lab, "STATE", runtime / "state.json"))
        self.enterContext(patch.object(lab, "handles"))
        self.enterContext(patch.object(lab, "known_users"))
        self.enterContext(patch.object(lab, "host_snapshot", return_value="baseline"))
        self.enterContext(patch.object(lab.time, "sleep"))
        names = (lab.CLIENT, lab.ROUTER, lab.W1)
        observed = {ns: {"lo": {}} for ns in names}
        links = {ns: {} for ns in names}
        for ns, dev, index in ((lab.CLIENT, "c-lan", 2), (lab.ROUTER, "r-lan", 2),
                               (lab.ROUTER, "r-w1", 3), (lab.W1, "w1-edge", 2)):
            row = dict(ifindex=index, link_index=3 if ns == lab.W1 else 2,
                       address=dev, linkinfo={"info_kind": "veth"})
            observed[ns][dev] = row
            links[ns][dev] = lab.fingerprint(row)
        state = dict(namespaces={ns: [4, i] for i, ns in enumerate(names)}, links=links,
                     phase="cleaning", workers={}, baseline="baseline")
        self.enterContext(patch.object(lab, "link_info", side_effect=observed.__getitem__))
        deleted = []

        def delete(ip, command, action, ns):
            self.assertEqual((ip, command, action), (lab.IP, "netns", "del"))
            deleted.append(ns)
            if ns == lab.ROUTER:
                del observed[lab.CLIENT]["c-lan"]

        self.enterContext(patch.object(lab, "run", side_effect=delete))
        with self.assertRaisesRegex(lab.LabError, "Unexpected interfaces in np-router"):
            lab.cleanup(state)
        saved = json.loads(lab.STATE.read_text())
        self.assertEqual(saved["intent"], "delete np-wan1")
        self.assertEqual(set(saved["namespaces"]), {lab.CLIENT, lab.ROUTER})
        self.assertEqual(set(saved["links"][lab.ROUTER]), {"r-lan"})
        self.assertEqual(deleted, [lab.W1])
        # Only the fixture removes the lingering peer. The helper never deletes it by name.
        del observed[lab.ROUTER]["r-w1"]
        lab.cleanup(saved)
        self.assertEqual(deleted, [lab.W1, lab.ROUTER, lab.CLIENT])
        self.assertFalse(runtime.exists())

    def test_primary_failure_survives_shutdown_and_cleanup_refusals(self):
        output = self.enterContext(redirect_stdout(StringIO()))
        command = self.enterContext(patch.object(trial, "lab", side_effect=RuntimeError("unexpected link")))
        collect = self.enterContext(patch.object(diagnostic, "collect", side_effect=RuntimeError("ticket expired")))
        with self.assertRaisesRegex(RuntimeError, "browser stalled") as error:
            with trial.finalize("Lab cleanup", trial.cleanup_trial, {}):
                with trial.finalize("Controller shutdown", Mock(side_effect=RuntimeError("stop failed"))):
                    raise RuntimeError("browser stalled")
        command.assert_called_once_with("cleanup")
        collect.assert_called_once_with()
        self.assertIn("stop failed", error.exception.__notes__[0])
        self.assertIn("unexpected link", error.exception.__notes__[1])
        self.assertIn("ticket expired", output.getvalue())

    def test_cleanup_failure_alone_fails_acceptance(self):
        with self.assertRaisesRegex(RuntimeError, "inventory mismatch"):
            with trial.finalize("Lab cleanup", Mock(side_effect=RuntimeError("inventory mismatch"))):
                pass

    def test_diagnostic_distinguishes_missing_extra_and_replaced_links(self):
        expected = {"r-lan": [2, 3, "aa", "veth"], "r-w1": [4, 5, "bb", "veth"]}
        rows = [{"ifname": "lo", "ifindex": 1},
                {"ifname": "r-lan", "ifindex": 2, "link_index": 3, "address": "cc",
                 "linkinfo": {"info_kind": "veth"}},
                {"ifname": "other", "ifindex": 6}]
        diff = diagnostic.compare(expected, rows)
        self.assertEqual(diff["missing"], ["r-w1"])
        self.assertEqual(diff["extra"], {"other": [6, None, None, None]})
        self.assertEqual(diff["changed"], {"r-lan": [2, 3, "cc", "veth"]})

    def test_diagnostic_rejects_conflicting_handle_before_namespace_queries(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        (root/lab.ROUTER).touch()
        state = dict(version=1, baseline="hash", namespaces={lab.ROUTER: [123, 456]})
        for key, value in (("RUN", root), ("HANDLES", root)):
            self.enterContext(patch.object(lab, key, value))
        self.enterContext(patch.object(lab, "trusted"))
        self.enterContext(patch.object(lab, "host_snapshot", return_value="hash"))
        self.enterContext(patch.object(lab, "run", return_value=Mock(stdout="")))
        with patch.object(diagnostic, "privileged", side_effect=[
            "state.json", "0:8180", json.dumps(state), "1 2"
        ]) as read:
            with self.assertRaisesRegex(lab.LabError, "Conflicting handle"):
                diagnostic.inspect({})
        self.assertFalse(any(call.args[0] == lab.IP for call in read.call_args_list))
