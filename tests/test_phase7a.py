"""Synthetic lifecycle checks. Never invoke sudo or create a network namespace."""
import json
import subprocess
from unittest.mock import Mock
from zipfile import ZipFile

import pytest

from lab import demo

NAMES = {name: [1, n] for n, name in enumerate(("np-client", "np-router", "np-wan1", "np-wan2"))}
ABSENT = {"phase": "absent"}
READY = {"phase": "ready", "namespaces": NAMES}


def test_packages_and_version_check(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "INSTALL", tmp_path)
    for name in demo.ARCHIVES:
        path = tmp_path / (name + ".pyz")
        path.write_bytes(demo.archive(name))
        assert demo.matches(name)
        with ZipFile(path, "a") as z:
            assert not any("api/" in p or "__pycache__" in p for p in z.namelist())
            assert ("controller/cli.py" in z.namelist()) == (name == "controller")
            z.writestr("unreviewed.py", "")
        assert not demo.matches(name)


def test_refuse_root_and_unspecified_operations(monkeypatch):
    monkeypatch.setattr(demo.os, "geteuid", lambda: 0)
    with pytest.raises(RuntimeError, match="ordinary"):
        demo.main()
    with pytest.raises(RuntimeError, match="Unsupported"):
        demo.lab("select")


@pytest.mark.parametrize("results,expected", [
    ([READY], ["status"]),
    ([ABSENT, RuntimeError("setup")], ["status", "setup"]),
    ([ABSENT, {"phase": "ready"}, READY, {}, {**READY, "namespaces": {"other": [1, 99]}}],
     ["status", "setup", "status", "start", "status"]),
])
def test_never_clean_an_existing_failed_or_replaced_lab(monkeypatch, results, expected):
    lab = Mock(side_effect=results)
    monkeypatch.setattr(demo, "lab", lab)
    with pytest.raises(RuntimeError):
        with demo.laboratory():
            pass
    assert [c.args[0] for c in lab.call_args_list] == expected


def test_service_failure_cleans_owned_lab(monkeypatch):
    lab = Mock(side_effect=[ABSENT, {"phase": "ready"}, READY, RuntimeError("service"),
                            READY, ABSENT, ABSENT])
    monkeypatch.setattr(demo, "lab", lab)
    monkeypatch.setattr(demo.os.path, "lexists", lambda _: False)
    with pytest.raises(RuntimeError, match="service"):
        with demo.laboratory():
            pytest.fail("service startup should fail")
    assert [c.args[0] for c in lab.call_args_list][-3:] == ["status", "cleanup", "status"]


def test_controller_requires_own_live_round_and_stops_on_error(tmp_path, monkeypatch):
    child = Mock()
    child.poll.return_value = None
    child.wait.return_value = 0

    def spawn(argv, stdout, **kwargs):
        assert argv == ["/usr/bin/sudo", "-n", "--", str(demo.HELPER),
                        "controller", "--api", "--simulation"]
        assert kwargs["stdin"] == subprocess.DEVNULL
        stdout.write(b'{"event":"startup","euid":65534,"session":"current","new_route":"primary"}\n')
        stdout.flush()
        return child

    fresh = {"session": "current", "stale": False, "simulation": {"revision": 0}}
    status = Mock(side_effect=[{**fresh, "session": "old"}, {**fresh, "stale": True}, fresh])
    lab = Mock(side_effect=[READY, {"controller": "stopping"}])
    monkeypatch.setattr(demo.subprocess, "Popen", spawn)
    monkeypatch.setattr(demo, "lab", lab)
    monkeypatch.setattr(demo, "status", status)
    with pytest.raises(RuntimeError, match="web failed"):
        with demo.controller(NAMES, tmp_path):
            assert status.call_count == 3
            raise RuntimeError("web failed")
    assert [c.args[0] for c in lab.call_args_list] == ["status", "stop-controller"]
    child.wait.assert_called_once_with(timeout=15)


def test_status_keeps_stale_observations_out_of_current_health(monkeypatch, capsys):
    stale = dict.fromkeys(("laboratory", "controller", "monitoring", "storage", "session", "round",
                           "observed_at", "active_route", "hold_remaining_s", "pending_action"))
    monkeypatch.setattr(demo, "status", lambda: {**stale, "stale": True,
                                                 "wans": {"primary": {"state": "healthy"}}})
    demo.show_status()
    assert json.loads(capsys.readouterr().out) == {**stale, "stale": True}


def test_console_dispatch_and_shutdown(tmp_path, monkeypatch):
    from contextlib import nullcontext
    from io import StringIO

    terminal = StringIO("select backup\nstatus\ncapture\ncapture\nstop\n")
    terminal.isatty = lambda: True
    monkeypatch.setattr(demo.sys, "stdin", terminal)
    monkeypatch.setattr(demo.select, "select", lambda *_: ([terminal], [], []))
    monkeypatch.setattr(demo.signal, "signal", Mock())
    monkeypatch.setattr(demo.os.path, "lexists", lambda _: False)
    monkeypatch.setattr(demo, "DATA", tmp_path)
    monkeypatch.setattr(demo, "ROOT", tmp_path)
    monkeypatch.setattr(demo, "check", Mock())
    monkeypatch.setattr(demo, "web", lambda _: nullcontext({}))
    monkeypatch.setattr(demo, "status", lambda: {"laboratory": "absent"})
    monkeypatch.setattr(demo, "show_status", Mock())
    worker = Mock()
    worker.poll.return_value = None
    monkeypatch.setattr(demo, "controller", lambda *_: nullcontext(worker))
    lab = Mock(side_effect=[ABSENT, {"phase": "ready"}, READY, {},
                            subprocess.CalledProcessError(1, "capture"), {"active": "primary"},
                            READY, ABSENT, ABSENT])
    monkeypatch.setattr(demo, "lab", lab)
    demo.demo()
    demo.show_status.assert_called_once()
    assert [c.args[0] for c in lab.call_args_list] == [
        "status", "setup", "status", "start", "capture", "capture", "status", "cleanup", "status"]
    captures = next(tmp_path.glob("run-*/captures.jsonl")).read_text().splitlines()
    assert len(captures) == 1 and json.loads(captures[0])["active"] == "primary"
