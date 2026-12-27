"""Opt-in WSL acceptance test. Run as the ordinary operator from the repository root."""
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

HELPER = "/usr/local/lib/netpilot/netpilot-lab"
IP = "/usr/sbin/ip"
NS = Path("/run/netns")
RUNTIME = Path("/run/netpilot-lab")


def expect(ok, message):
    if not ok:
        raise RuntimeError(message)


def command(*args, success=True):
    r = subprocess.run(args, text=True, capture_output=True, timeout=90)
    if success:
        expect(r.returncode == 0, f"{' '.join(args)}: {r.stderr.strip()}")
    return r


def lab(*args):
    data = json.loads(command("sudo", "--", HELPER, *args).stdout)
    print(" ".join(args), json.dumps(data, sort_keys=True), flush=True)
    return data


def namespace_ids():
    if not NS.exists():
        return {}
    return {p.name: (p.stat().st_dev, p.stat().st_ino) for p in NS.iterdir()}


def snapshot():
    inventory = {"namespaces": namespace_ids()}
    inventory["links"] = sorted((r["ifindex"], r["ifname"], r.get("address"), r["mtu"], sorted(r["flags"]))
                                for r in json.loads(command(IP, "-j", "link").stdout))
    for family in ("-4", "-6"):
        table = json.loads(command(IP, "-j", family, "route", "show", "table", "all").stdout)
        for row in table:
            row.pop("expires", None)
        inventory[family] = sorted(json.dumps(row, sort_keys=True) for row in table)
    return inventory


def collision_trial():
    # The test owns this exact disposable fixture. The lab has no ownership record for it.
    name = "np-client"
    command("sudo", "--", IP, "netns", "add", name)
    identity = namespace_ids()[name]
    try:
        for action in ("setup", "cleanup"):
            r = command("sudo", "--", HELPER, action, success=False)
            expect(r.returncode != 0 and f"Unowned namespace {name}" in r.stderr,
                   f"Unexpected collision result for {action}: {r.stderr}")
            expect(namespace_ids().get(name) == identity, "Collision fixture changed")
        print("setup and cleanup refused foreign fixture", identity, flush=True)
    finally:
        expect(namespace_ids().get(name) == identity, "Fixture identity changed; inspect manually")
        expect(not command("sudo", "--", IP, "netns", "pids", name).stdout.strip(), "Fixture has users")
        links = json.loads(command("sudo", "--", IP, "-n", name, "-j", "link").stdout)
        expect([r["ifname"] for r in links] == ["lo"], "Fixture acquired a foreign interface")
        command("sudo", "--", IP, "netns", "del", name)


def forwarding_trials():
    expected = {"np-router": {"r-lan", "r-w1", "r-w2"}, "np-client": {"c-lan"},
                "np-wan1": {"w1-edge"}, "np-wan2": {"w2-edge"}}
    first = lab("status")
    expect(set(first["namespaces"]) == set(expected) and
           {ns: set(links) for ns, links in first["links"].items()} == expected, "Topology mismatch")
    lab("setup")
    expect(first == lab("status"), "Repeated setup changed the lab")
    lab("start")
    workers = lab("status")["workers"]
    expect(len(workers) == 4 and all(w["running"] and w["euid"] == 65534 and w["cap_eff"] == 0
                                     for w in workers.values()), "Service privileges")
    lab("start")
    expect(lab("status")["workers"] == workers, "Repeated start changed the workers")
    for wan in ("primary", "backup"):
        lab("select", wan)
        expect(lab("capture")["active"] == wan, "Capture route mismatch")
        for target in ("primary", "backup"):
            expect(lab("check", target)["http_body"] == target, "Independent WAN check")

    lab("reset")
    base = lab("check", "primary")
    lab("impair", "primary", "--delay-ms", "250")
    delayed = lab("check", "primary")
    expect(delayed["mean_rtt_ms"] >= base["mean_rtt_ms"] + 200, "Delay effect missing")
    lab("restore", "primary")
    lab("impair", "primary", "--loss-percent", "50")
    partial = lab("sample", "primary")
    expect(0 < partial["received"] < partial["sent"], "Partial loss was not observed")
    lab("outage", "primary")
    for target in ("client", "primary"):
        expect(lab("sample", target)["received"] == 0, f"Outage did not isolate {target}")
    lab("check", "backup")
    lab("select", "backup")
    lab("check", "client")
    lab("reset")
    expect(lab("check", "client")["http_body"] == "primary", "Baseline reset failed")
    expect(not lab("status")["faults"], "Fault remains after reset")
    lab("stop")
    lab("stop")
    expect(not lab("status")["workers"], "Workers survived stop")


def main():
    print(datetime.datetime.now(datetime.timezone.utc).isoformat(), os.uname().release, flush=True)
    expect(os.geteuid() != 0, "Run the acceptance driver as your ordinary WSL user")
    expect(Path(HELPER).is_file(), f"Install the reviewed helper at {HELPER}")
    expect(Path("/usr/sbin/dnsmasq").is_file(), "Install the approved dnsmasq-base package")
    ping = Path(HELPER).with_name("ping")
    expect(ping.is_file(), f"Install the capability-free iputils copy at {ping}")
    source = Path(__file__).resolve().parents[1] / "lab/netpilot_lab.py"
    expect(source.read_bytes() == Path(HELPER).read_bytes(), "Installed helper differs from checkout")
    expect(lab("status")["phase"] == "absent", "Live test requires a clean start")
    before = snapshot()
    collision_trial()
    lab("test-rollback")
    lab("setup")
    try:
        forwarding_trials()
    finally:
        lab("cleanup")
    lab("cleanup")
    expect(lab("status")["phase"] == "absent" and not RUNTIME.exists(), "Runtime state leaked")
    after = snapshot()
    expect(before == after, "Host routes, interfaces or namespace handles changed")
    print("PASS live acceptance: host IPv4/IPv6 routes, interfaces and namespace handles match; "
          "runtime absent", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.exit(f"Live acceptance incomplete: {exc}")
