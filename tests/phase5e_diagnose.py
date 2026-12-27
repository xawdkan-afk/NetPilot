"""Read-only WSL inventory. Run as the operator with an interactive sudo ticket."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import mkdtemp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lab import netpilot_lab as lab


def privileged(*args):
    return subprocess.run(["sudo", "-n", "--", *args], capture_output=True, text=True,
                          timeout=12, check=True).stdout


def compare(expected, rows):
    actual = {r["ifname"]: lab.fingerprint(r) for r in rows}
    names = {"lo", *expected}
    return dict(extra={k: actual[k] for k in actual.keys() - names},
                missing=sorted(names - actual.keys()),
                changed={k: actual[k] for k in expected.keys() & actual.keys()
                         if actual[k] != expected[k]})


def inspect(report):
    report["host"] = lab.host_snapshot()
    report["namespaces"] = lab.run(lab.IP, "netns", "list").stdout.splitlines()
    report["api_socket_present"] = os.path.lexists(f"/run/netpilot-api-{os.getuid()}.sock")
    if not os.path.lexists(lab.RUN):
        report["runtime"] = "absent"
        return
    lab.trusted(lab.RUN)
    lab.require(lab.RUN.is_dir(), "Invalid runtime directory")
    report["runtime"] = privileged("/usr/bin/ls", "-lAn", lab.RUN).splitlines()
    metadata = privileged("/usr/bin/stat", "-c", "%u:%f", lab.STATE).strip()
    lab.require(metadata == f"0:{stat.S_IFREG | 0o600:x}", f"Unexpected journal metadata {metadata}")
    state = json.loads(privileged("/usr/bin/cat", lab.STATE))
    report["manifest"] = state
    report["baseline_match"] = report["host"] == state["baseline"]
    lab.require(state["version"] == 1 and set(state["namespaces"]) <= set(lab.NAMES),
                "Unexpected manifest")
    report["handles"] = {}
    # PID 1's namespace identity may require privilege. Never enter an unverified handle.
    initial = list(map(int, privileged("/usr/bin/stat", "-Lc", "%d %i", "/proc/1/ns/net").split()))
    lab.require(initial not in state["namespaces"].values(), "Initial namespace conflict")
    seen = [lab.ident(Path("/proc/self/ns/net"))]
    for ns in lab.NAMES:
        handle = lab.HANDLES / ns
        lab.require(not os.path.lexists(Path("/etc/netns") / ns), f"Foreign config: {ns}")
        if ns not in state["namespaces"]:
            lab.require(not os.path.lexists(handle), f"Unowned handle: {ns}")
            continue
        identity = state["namespaces"][ns]
        lab.require(not handle.is_symlink(), f"Symlink handle: {ns}")
        report["handles"][ns] = lab.ident(handle)
        lab.require(report["handles"][ns] == identity and identity not in seen,
                    f"Conflicting handle: {ns}")
        seen.append(identity)
    for ns in state["namespaces"]:
        rows = json.loads(privileged(lab.IP, "-n", ns, "-j", "-d", "link", "show"))
        report[ns] = dict(links=rows, difference=compare(state["links"].get(ns, {}), rows))
        pids = privileged(lab.IP, "netns", "pids", ns).split()
        report[ns]["pids"] = pids
        if pids:
            report[ns]["processes"] = lab.run("/usr/bin/ps", "-o", "pid,ppid,uid,stat,comm",
                                             "-p", ",".join(pids), check=False).stdout.splitlines()
        for key, command in (("addresses", ["address", "show"]), ("routes", ["route", "show", "table", "all"])):
            report[ns][key] = json.loads(privileged(lab.IP, "-n", ns, "-j", "-4", *command))
    report["manifest_unchanged"] = state == json.loads(privileged("/usr/bin/cat", lab.STATE))
    report["host_unchanged"] = report["host"] == lab.host_snapshot()


def collect(folder=Path("var/phase5e")):
    lab.require(os.geteuid() != 0, "Run as ordinary operator")
    folder.mkdir(parents=True, exist_ok=True)
    path = Path(mkdtemp(dir=folder, prefix="diagnostic-")) / "inventory.json"
    report = {}
    try:
        inspect(report)
    except subprocess.CalledProcessError as exc:
        report["error"] = exc.stderr.strip()
        raise
    finally:
        path.write_text(json.dumps(report, indent=2))
        print("Read-only inventory:", path, flush=True)
        print("Host baseline match:", report.get("baseline_match"))
        for ns in lab.NAMES:
            if ns in report:
                print(ns, report[ns]["difference"], "pids", report[ns].get("pids"))


if __name__ == "__main__":
    collect()
