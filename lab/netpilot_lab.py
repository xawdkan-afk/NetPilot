#!/usr/bin/python3 -I
"""NetPilot Phase 1 operator CLI. Install the reviewed file before using sudo."""
import argparse
import contextlib
import contextvars
from datetime import datetime, timezone
import fcntl
import hashlib
import http.server
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import select
import signal
import stat
import socket
import subprocess
import sys
import tempfile
import time

INSTALL = Path("/usr/local/lib/netpilot/netpilot-lab")
PING = INSTALL.with_name("ping")
RUN = Path("/run/netpilot-lab")
STATE = RUN / "state.json"
HANDLES = Path("/run/netns")
CLIENT, ROUTER, W1, W2 = NAMES = ("np-client", "np-router", "np-wan1", "np-wan2")
WANS = {"primary": (W1, "r-w1", "w1-edge", "10.77.1.1", "10.77.1.2"),
        "backup": (W2, "r-w2", "w2-edge", "10.77.2.1", "10.77.2.2")}
PAIRS = ((CLIENT, "c-lan", ROUTER, "r-lan"), (ROUTER, "r-w1", W1, "w1-edge"),
         (ROUTER, "r-w2", W2, "w2-edge"))
ADDR = {CLIENT: {"c-lan": "10.77.0.2/30"},
        ROUTER: {"r-lan": "10.77.0.1/30", "r-w1": "10.77.1.1/30", "r-w2": "10.77.2.1/30"},
        W1: {"w1-edge": "10.77.1.2/30"}, W2: {"w2-edge": "10.77.2.2/30"}}
VIP = "192.0.2.80"
FQDN = "app.netpilot.test."
IP = "/usr/sbin/ip"
TC = "/usr/sbin/tc"
TCPDUMP = "/usr/bin/tcpdump"
DNS = "/usr/sbin/dnsmasq"
DROP = ["/usr/bin/setpriv", "--reuid=65534", "--regid=65534", "--clear-groups",
        "--bounding-set=-all", "--inh-caps=-all", "--ambient-caps=-all", "--no-new-privs"]
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "HOME": "/"}
KW = dict(env=ENV, cwd="/", stdin=subprocess.DEVNULL)


COMMAND_DEADLINE = contextvars.ContextVar("command_deadline", default=None)


class LabError(RuntimeError):
    pass


def require(condition, message):
    if not condition:
        raise LabError(message)


def run(*args, check=True, timeout=12):
    if (end := COMMAND_DEADLINE.get()) is not None:
        timeout = min(timeout, end - time.monotonic())
        require(timeout > 0, "Actuator deadline expired")
    result = subprocess.run(args, capture_output=True, text=True, timeout=timeout, **KW)
    if check and result.returncode:
        raise LabError(f"{' '.join(args)} [{result.returncode}] {result.stderr.strip()}")
    return result


def ip(ns, *args):
    return run(IP, "-n", ns, *args).stdout


def rows(ns, *args):
    return json.loads(ip(ns, "-j", *args))


def inside(ns, *args, ordinary=False):
    require(ns in NAMES, "Unknown namespace")
    return ["/usr/bin/nsenter", f"--net={HANDLES / ns}", "--", *(DROP if ordinary else []), *args]


def ident(path):
    s = path.stat()
    return [s.st_dev, s.st_ino]


def trusted(path):
    s = path.lstat()
    require(s.st_uid == 0 and not s.st_mode & 0o022 and not stat.S_ISLNK(s.st_mode),
            f"Unsafe owner, mode or symlink at {path}")


def verify_ping():
    require(PING.is_file(), f"Install the lab copy of iputils-ping at {PING}")
    trusted(PING)
    require(stat.S_IMODE(PING.stat().st_mode) == 0o755 and
            "security.capability" not in os.listxattr(PING), f"Expected mode 0755 and no file capabilities on {PING}")
    require(PING.read_bytes() == Path("/usr/bin/ping").read_bytes(),
            f"Refresh {PING} from the installed iputils-ping package")


def save(state):
    with tempfile.NamedTemporaryFile(mode="w", dir=RUN, prefix="journal-", delete=False) as f:
        json.dump(state, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, STATE)


def load():
    if not os.path.lexists(RUN):
        return None
    trusted(RUN)
    require(RUN.is_dir() and STATE.is_file(), f"Unrecognized runtime directory {RUN}")
    trusted(STATE)
    state = json.loads(STATE.read_text())
    require(state["version"] == 1 and set(state["namespaces"]) <= set(NAMES),
            "Unrecognized manifest")
    return state


def handles(state):
    owned = state["namespaces"] if state else {}
    seen = [ident(Path("/proc/self/ns/net")), ident(Path("/proc/1/ns/net"))]
    for name in NAMES:
        path = HANDLES / name
        require(not os.path.lexists(Path("/etc/netns") / name),
                f"Foreign per-namespace configuration for {name}")
        if name in owned:
            require(not path.is_symlink() and ident(path) == owned[name] and owned[name] not in seen,
                    f"Namespace identity conflict at {name}")
            seen.append(owned[name])
        else:
            require(not os.path.lexists(path), f"Unowned namespace {name}")


def link_info(ns):
    return {r["ifname"]: r for r in rows(ns, "-d", "link", "show")}


def fingerprint(row):
    return [row["ifindex"], row.get("link_index"), row.get("address"),
            row.get("linkinfo", {}).get("info_kind")]


def check_links(state):
    for ns in state["namespaces"]:
        observed = link_info(ns)
        expected = state["links"].get(ns, {})
        names = {"lo", *expected}
        if set(observed) != names:
            extra = {k: fingerprint(observed[k]) for k in observed.keys() - names if "ifindex" in observed[k]}
            raise LabError(f"Unexpected interfaces in {ns}: missing={sorted(names - observed.keys())} "
                           f"extra={sorted(observed.keys() - names)} fingerprints={extra}")
        for dev, identity in expected.items():
            require(fingerprint(observed[dev]) == identity, f"Interface identity conflict {ns}/{dev}")


def routes(ns):
    return rows(ns, "-4", "route", "show", "table", "main")


def active():
    defaults = [r for r in routes(ROUTER) if r["dst"] == "default"]
    require(len(defaults) == 1, "Expected one router default")
    for wan, (_, dev, _, _, gw) in WANS.items():
        if defaults[0].get("gateway") == gw and defaults[0].get("dev") == dev:
            return wan
    raise LabError("Unrecognized router default")


def expected_routes(ns, wan):
    # Destination, type, next hop, output device in the main IPv4 table.
    result = {(str(ipaddress.ip_interface(addr).network),
               "unicast", None, dev) for dev, addr in ADDR[ns].items()}
    if ns == CLIENT:
        result.add(("default", "unicast", "10.77.0.1", "c-lan"))
    elif ns == ROUTER:
        _, dev, _, _, gw = WANS[wan]
        result.add(("default", "unicast", gw, dev))
        for i in (1, 2):
            result.add((f"10.77.{i}.0/24", "unreachable", None, None))
    else:
        _, _, dev, src, _ = next(w for w in WANS.values() if w[0] == ns)
        result.add(("10.77.0.0/30", "unicast", src, dev))
    return result


def verify_config(state):
    wan = active()
    for ns in NAMES:
        expected = {dev: {addr} for dev, addr in ADDR[ns].items()}
        expected["lo"] = {"127.0.0.1/8"}
        if ns in (W1, W2):
            expected["lo"].add(VIP + "/32")
        for link in rows(ns, "-4", "address", "show"):
            actual = {f"{a['local']}/{a['prefixlen']}" for a in link["addr_info"]}
            require(actual == expected.pop(link["ifname"]) and "UP" in link["flags"],
                    f"Address or link state conflict in {ns}/{link['ifname']}")
        require(not expected, f"Missing address in {ns}")
        table = routes(ns)
        require(all(not r.get("metric") and not r.get("multipath") for r in table),
                f"Unexpected route metric or multipath in {ns}")
        observed = {(r["dst"], r.get("type", "unicast"), r.get("gateway"), r.get("dev"))
                    for r in table}
        require(observed == expected_routes(ns, wan) and len(table) == len(observed),
                f"Route inventory conflict in {ns}: {table}")
        forwarding = run(*inside(ns, "/usr/sbin/sysctl", "-n", "net.ipv4.ip_forward")).stdout
        require(forwarding.strip() == ("1" if ns == ROUTER else "0"), f"Unexpected forwarding in {ns}")
        owned_fault_devs = {w[2] for w in WANS.values() if w[0] == ns}
        entries = json.loads(run(*inside(ns, TC, "-j", "qdisc", "show")).stdout)
        for entry in entries:
            if entry["dev"] not in owned_fault_devs:
                require(entry["kind"] == "noqueue" and entry["handle"] == "0:",
                        f"Unexpected qdisc in {ns}/{entry['dev']}")
    for path in WANS:
        qdisc(state, path)
    return wan


def verified_route():
    wan = active()
    _, dev, _, _, gw = WANS[wan]
    lookup = rows(ROUTER, "route", "get", VIP, "from", "10.77.0.2", "iif", "r-lan")[0]
    require(lookup.get("dev") == dev and lookup.get("gateway") == gw, "Forwarded route read-back failed")
    return wan, lookup


def select_wan(wan, *, discard_ack=False):
    active()
    _, dev, _, _, gw = WANS[wan]
    ip(ROUTER, "route", "replace", "default", "via", gw, "dev", dev)
    if discard_ack:
        raise LabError("Acceptance trial: discarded route write acknowledgement")
    observed, lookup = verified_route()
    require(observed == wan, "Default did not change to the requested WAN")
    return lookup


def route_revision(state):
    state["route_revision"] = state.get("route_revision", 0) + 1
    save(state)


def host_snapshot():
    # Compare stable link attributes and both routing tables. Route expiry is a countdown.
    links = json.loads(run(IP, "-j", "link", "show").stdout)
    snapshot = {"links": sorted((r["ifindex"], r["ifname"], r.get("address"), r["mtu"],
                                 sorted(r["flags"])) for r in links)}
    for family in ("-4", "-6"):
        table = json.loads(run(IP, "-j", family, "route", "show", "table", "all").stdout)
        for route in table:
            route.pop("expires", None)
        snapshot[family] = sorted(json.dumps(row, sort_keys=True) for row in table)
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


class RollbackTrial(Exception):
    """Deliberate interruption used only by the clean-start acceptance check."""


def setup(rollback_trial=False):
    state = load()
    handles(state)
    if state:
        require(state["phase"] == "ready", "Incomplete setup. Run cleanup and inspect any conflicts.")
        check_links(state)
        verify_config(state)
        return state
    baseline = host_snapshot()
    RUN.mkdir(mode=0o700)
    state = dict(version=1, baseline=baseline, phase="building", namespaces={}, links={}, workers={}, faults={})
    save(state)
    try:
        for ns in NAMES:
            state["intent"] = f"create {ns}"
            save(state)
            run(IP, "netns", "add", ns)
            state["namespaces"][ns] = ident(HANDLES / ns)
            save(state)
            handles(state)
            ip(ns, "link", "set", "lo", "up")
        for a, ad, b, bd in PAIRS:
            state["intent"] = f"create {a}/{ad} and {b}/{bd}"
            save(state)
            ip(a, "link", "add", ad, "type", "veth", "peer", "name", bd, "netns", b)
            left, right = fingerprint(link_info(a)[ad]), fingerprint(link_info(b)[bd])
            require(left[0] == right[1] and left[1] == right[0] and left[3] == right[3] == "veth",
                    "Peer creation read-back failed")
            state["links"].setdefault(a, {})[ad] = left
            state["links"].setdefault(b, {})[bd] = right
            save(state)
        if rollback_trial:
            raise RollbackTrial()
        for ns, addresses in ADDR.items():
            for dev, addr in addresses.items():
                ip(ns, "address", "add", addr, "dev", dev)
                ip(ns, "link", "set", dev, "up")
        for ns in NAMES:
            value = 1 if ns == ROUTER else 0
            run(*inside(ns, "/usr/sbin/sysctl", "-qw", f"net.ipv4.ip_forward={value}"))
        for ns in (CLIENT, ROUTER):
            run(*inside(ns, "/usr/sbin/sysctl", "-qw", "net.ipv4.ping_group_range=65534 65534"))
        ip(CLIENT, "route", "add", "default", "via", "10.77.0.1")
        for ns, _, dev, src, _ in WANS.values():
            ip(ns, "address", "add", VIP + "/32", "dev", "lo")
            ip(ns, "route", "add", "10.77.0.0/30", "via", src, "dev", dev)
        for i in (1, 2):
            ip(ROUTER, "route", "add", "unreachable", f"10.77.{i}.0/24")
        ip(ROUTER, "route", "add", "default", "via", "10.77.1.2", "dev", "r-w1")
        check_links(state)
        verify_config(state)
        require(host_snapshot() == baseline, "Host interface or route inventory changed during setup")
        state.update(phase="ready", intent=None)
        save(state)
        return state
    except (Exception, KeyboardInterrupt):
        print("Setup failed. Attempting verified cleanup.", file=sys.stderr)
        cleanup(state)
        raise


def qdisc(state, wan):
    ns, _, dev, _, _ = WANS[wan]
    entries = json.loads(run(*inside(ns, TC, "-j", "qdisc", "show", "dev", dev)).stdout)
    require(len(entries) == 1 and entries[0].get("root"), f"Unexpected qdisc inventory on {dev}")
    row = entries[0]
    key = (row["kind"], row["handle"])
    current = state["faults"].get(wan)
    allowed = {("noqueue", "0:")} if current is None else {("netem", "10:")}
    if current and current.get("pending"):
        allowed.add(("noqueue", "0:"))
    require(key in allowed, f"Unowned or inconsistent qdisc on {dev}")
    if current and "options" in current:
        require(row.get("options") == current["options"], f"Qdisc options changed on {dev}")
    return row


def fault(state, wan, delay, loss):
    require(0 <= delay <= 2000 and 0 <= loss <= 100, "Fault outside bounds")
    row = qdisc(state, wan)
    ns, _, dev, _, _ = WANS[wan]
    target = dict(delay_ms=delay, loss_percent=loss)
    state["fault_revision"] = state.get("fault_revision", 0) + 1
    state["faults"][wan] = {**target, "pending": True}
    save(state)
    if delay or loss:
        op = "change" if row["kind"] == "netem" else "add"
        run(*inside(ns, TC, "qdisc", op, "dev", dev, "root", "handle", "10:",
                    "netem", "delay", f"{delay}ms", "loss", f"{loss}%"))
        state["faults"][wan] = target
    else:
        if row["kind"] == "netem":
            run(*inside(ns, TC, "qdisc", "del", "dev", dev, "root", "handle", "10:"))
        del state["faults"][wan]
    actual = qdisc(state, wan)
    if delay or loss:
        state["faults"][wan]["options"] = actual.get("options")
    save(state)


def proc_record(pid):
    text = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    if text[0] == "Z":
        return None
    return {"pid": pid, "start": int(text[19])}


def living(record):
    try:
        return proc_record(record["pid"]) == record
    except FileNotFoundError:
        return False


def worker_ns(key):
    return WANS[key.split("/")[0]][0]


def stop_workers(state, keys=None):
    for key in list(state["workers"]) if keys is None else keys:
        record = state["workers"][key]
        if living(record):
            try:
                fd = os.pidfd_open(record["pid"])
            except ProcessLookupError:
                fd = None
            if fd is not None:
                try:
                    if living(record):
                        require(ident(Path(f"/proc/{record['pid']}/ns/net")) ==
                                state["namespaces"][worker_ns(key)], f"Worker namespace conflict {key}")
                        signal.pidfd_send_signal(fd, signal.SIGTERM)
                        poll = select.poll()
                        poll.register(fd, select.POLLIN)
                        require(poll.poll(2500), f"Worker did not exit: {key}")
                finally:
                    os.close(fd)
        del state["workers"][key]
        save(state)


def known_users(state, namespaces=None):
    for ns in state["namespaces"] if namespaces is None else namespaces:
        known = {r["pid"] for k, r in state["workers"].items() if worker_ns(k) == ns and living(r)}
        pids = {int(p) for p in run(IP, "netns", "pids", ns).stdout.split()}
        require(pids <= known, f"Unexpected namespace users in {ns}: {sorted(pids - known)}")


def cleanup(state):
    handles(state)
    if not state:
        return
    check_links(state)
    with controller_lease():
        pass  # The lifecycle lock prevents new launches during teardown.
    known_users(state)
    if state["phase"] == "ready":
        verify_config(state)
    # Only recorded files are eligible for removal. A crashed journal stays for inspection.
    require({p.name for p in RUN.iterdir()} <= {"state.json", "services.log"},
            "Unrecognized runtime files. Inspect before cleanup.")
    remove_api_socket(state)
    stop_workers(state)
    state["phase"] = "cleaning"
    save(state)
    for ns in reversed(NAMES):
        if ns not in state["namespaces"]:
            continue
        handles(state)
        known_users(state)
        check_links(state)
        state["intent"] = f"delete {ns}"
        save(state)
        run(IP, "netns", "del", ns)
        del state["namespaces"][ns]
        state["links"].pop(ns, None)
        for a, ad, b, bd in PAIRS:
            if ns == a:
                state["links"].get(b, {}).pop(bd, None)
            elif ns == b:
                state["links"].get(a, {}).pop(ad, None)
        save(state)
        # The kernel may finish peer teardown after the final netns reference is released.
        for attempt in range(40):
            try:
                check_links(state)
                break
            except LabError:
                if attempt == 39:
                    raise
                time.sleep(.05)
    (RUN / "services.log").unlink(missing_ok=True)
    STATE.unlink()
    RUN.rmdir()
    require(host_snapshot() == state["baseline"], "Lab removed. Host inventory differs from setup baseline.")


def service_command(wan, service):
    ns, _, _, _, gateway = WANS[wan]
    if service == "dns":
        args = [DNS, "--keep-in-foreground", "--conf-file=/dev/null", "--no-resolv", "--no-hosts",
                "--no-poll", "--log-facility=-", "--pid-file=", "--port=1053", "--bind-interfaces",
                f"--listen-address={gateway},{VIP}", "--local=/netpilot.test/",
                f"--host-record={FQDN.rstrip('.')},{VIP}"]
    else:
        args = ["/usr/bin/python3", "-I", str(INSTALL), "_http", wan]
    return inside(ns, *args, ordinary=True)


class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health.txt":
            self.send_error(404)
            return
        body = (self.server.wan + "\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def serve_http(wan):
    require(os.geteuid() == 65534 and ident(Path("/proc/self/ns/net")) == ident(HANDLES / WANS[wan][0]),
            "HTTP worker requires its unprivileged WAN namespace")

    with http.server.HTTPServer(("0.0.0.0", 8080), Health) as server:
        server.wan = wan
        server.serve_forever()


def worker_detail(record):
    if not living(record):
        return {"running": False}
    fields = dict(line.split(":", 1) for line in Path(f"/proc/{record['pid']}/status").read_text().splitlines()
                  if ":" in line)
    return {**record, "running": True, "euid": int(fields["Uid"].split()[1]),
            "cap_eff": int(fields["CapEff"].strip(), 16)}


def probe_context(target):
    if target == "client":
        return CLIENT, "10.77.0.2", VIP, active()
    _, dev, _, src, gw = WANS[target]
    lookup = rows(ROUTER, "route", "get", gw, "from", src)[0]
    require(lookup.get("dev") == dev, f"Independent route mismatch for {target}")
    return ROUTER, src, gw, target


def services(ns, src, dest, wan):
    dns = run(*inside(ns, "/usr/bin/dig", "-r", "-b", src, "@" + dest, "-p", "1053",
                      FQDN, "A", "+short", "+time=2", "+tries=1", ordinary=True)).stdout.strip()
    require(dns == VIP, f"Unexpected DNS answer from {dest}: {dns}")
    # Follow the DNS result only on the client. Router checks stay on their pinned WAN.
    http_dest = dns if ns == CLIENT else dest
    response = run(*inside(ns, "/usr/bin/curl", "-q", "--noproxy", "*", "--interface", src,
                           "--max-time", "3", "--silent", "--show-error", "--write-out",
                           "\n%{http_code}", f"http://{http_dest}:8080/health.txt", ordinary=True)).stdout
    body, status = response.rsplit("\n", 1)
    require(status == "200" and body == wan + "\n", f"Unexpected HTTP reply from {http_dest}")
    return {"dns_A": dns, "http_status": 200, "http_body": wan}


def start(state):
    require(os.access(DNS, os.X_OK), "Missing /usr/sbin/dnsmasq (Ubuntu dnsmasq-base)")
    known_users(state, (W1, W2))
    before = dict(state["workers"])
    try:
        with (RUN / "services.log").open("ab") as log:
            for wan in WANS:
                for svc in ("dns", "http"):
                    key = f"{wan}/{svc}"
                    record = state["workers"].get(key)
                    if record and living(record):
                        continue
                    state["intent"] = f"start {key}"
                    save(state)
                    p = subprocess.Popen(service_command(wan, svc), stdout=log, stderr=log,
                                         start_new_session=True, **KW)
                    record = proc_record(p.pid)
                    require(record, f"{key} exited during startup. Inspect {log.name}")
                    state["workers"][key] = record
                    save(state)
        for wan in WANS:
            deadline = time.monotonic() + 6
            while True:
                try:
                    ns, src, dest, _ = probe_context(wan)
                    services(ns, src, dest, wan)
                    for svc in ("dns", "http"):
                        detail = worker_detail(state["workers"][f"{wan}/{svc}"])
                        require(detail["running"] and detail["euid"] == 65534 and detail["cap_eff"] == 0,
                                f"{wan}/{svc} failed its privilege check")
                    break
                except LabError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(.1)
        state["intent"] = None
        save(state)
    except (Exception, KeyboardInterrupt):
        # Preserve previously running services when a repair/start attempt fails.
        for key in list(state["workers"]):
            if before.get(key) != state["workers"][key]:
                stop_workers(state, [key])
        raise


def sample(target, count):
    ns, src, dest, _ = probe_context(target)
    result = run(*inside(ns, str(PING), "-n", "-I", src, "-c", str(count), "-i", "0.2",
                         "-W", "2", dest, ordinary=True), check=False, timeout=15)
    counts = re.search(r"(\d+) packets transmitted, (\d+) received", result.stdout)
    require(result.returncode in (0, 1) and counts and int(counts[1]) == count,
            f"ICMP execution error: {result.stderr.strip()}")
    rtt = re.search(r"min/avg/max/(?:mdev|stddev) = [\d.]+/([\d.]+)", result.stdout)
    return {"source": src, "destination": dest, "sent": count, "received": int(counts[2]),
            "mean_rtt_ms": float(rtt[1]) if rtt else None}


def check(target):
    ns, src, dest, wan = probe_context(target)
    icmp = sample(target, 2)
    require(icmp["received"] == 2, f"ICMP reachability failed: {icmp}")
    return {**icmp, **services(ns, src, dest, wan)}


def capture():
    """Capture a new HTTP connection on both router WAN interfaces under the lifecycle lock."""
    wan = active()
    with contextlib.ExitStack() as stack:
        captures = {}
        for path, (_, dev, _, _, _) in WANS.items():
            out = stack.enter_context(tempfile.TemporaryFile(dir=RUN))
            err = stack.enter_context(tempfile.TemporaryFile(dir=RUN))
            cmd = inside(ROUTER, "/usr/bin/timeout", "--foreground", "--signal=INT", "--kill-after=2",
                         "15", TCPDUMP, "-p", "-nn", "-i", dev, "--immediate-mode", "-U",
                         "-s", "96", "-c", "64", "-Z", "nobody", "-w", "-", "tcp", "port", "8080",
                         "and", "host", "10.77.0.2", "and", "host", VIP)
            proc = subprocess.Popen(cmd, stdout=out, stderr=err, **KW)
            stack.callback(finish_capture, proc)
            captures[path] = proc, out, err
            deadline = time.monotonic() + 3
            while b"listening on" not in os.pread(err.fileno(), 4096, 0):
                require(proc.poll() is None and time.monotonic() < deadline,
                        f"Capture failed on {dev}: {os.pread(err.fileno(), 4096, 0)!r}")
                time.sleep(.02)
        result = check("client")
        time.sleep(.25)
        evidence = {}
        for path, (proc, out, err) in captures.items():
            finish_capture(proc)
            require(proc.returncode == 0 and b"0 packets dropped by kernel" in os.pread(err.fileno(), 8192, 0),
                    f"Incomplete capture on {path}")
            out.seek(0)
            read = subprocess.run([TCPDUMP, "-nn", "-tt", "-r", "-"], stdin=out, cwd="/", env=ENV,
                                  capture_output=True, text=True, check=True, timeout=4)
            packets = read.stdout.splitlines()
            evidence[path] = {"count": len(packets), "examples": packets[:3]}
            if path == wan:
                require(any(f"> {VIP}.8080:" in p for p in packets)
                        and any(f"IP {VIP}.8080 >" in p for p in packets), f"Missing traffic on {wan}")
            else:
                require(not packets, f"Unexpected client flow on {path}")
        return {"active": wan, "client_result": result, "capture": evidence}


def finish_capture(proc):
    if proc.poll() is None:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    s = p.add_subparsers(dest="action", required=True)
    for name in ("setup", "start", "status", "stop", "cleanup", "reset", "capture", "test-rollback"):
        s.add_parser(name)
    for name in ("select", "outage", "restore", "impair"):
        sub = s.add_parser(name)
        sub.add_argument("wan", choices=WANS)
        if name == "impair":
            sub.add_argument("--delay-ms", type=int, default=0)
            sub.add_argument("--loss-percent", type=float, default=0)
    svc = s.add_parser("stop-service")
    svc.add_argument("wan", choices=WANS)
    svc.add_argument("service", choices=("http", "dns"))
    for name in ("check", "sample"):
        s.add_parser(name).add_argument("target", choices=["client", *WANS])
    monitor = s.add_parser("monitor", help="observe both WANs from the unprivileged router namespace worker")
    controller = s.add_parser("controller", help="run the automatic dual-WAN controller")
    for command in ("request-failback", "stop-controller"):
        s.add_parser(command)
    s.add_parser("client-watch").add_argument("--soak", action="store_true")
    controller.add_argument("--test-actuator", action="store_true",
                            help="acceptance only: refuse first selection, discard second write acknowledgement")
    for key, kind in (("failures", int), ("eligible", int), ("recovery", int), ("hold-down", float)):
        controller.add_argument("--" + key, type=kind)
    controller.add_argument("--simulation", action="store_true", help="allow verified netem profiles with --api")
    controller.add_argument("--api", action="store_true", help="enable local operator API connection")
    controller.add_argument("--no-auto-failback", action="store_true")
    controller.add_argument("--retain-degraded", action="store_true")
    for key, kind in (("interval", float), ("timeout", int), ("latency-ms", float),
                      ("loss-percent", float), ("rounds", int)):
        monitor.add_argument("--" + key, type=kind)
        controller.add_argument("--" + key, type=kind)
    return p


def monitor_context(state):
    paths = [dict(name=name, interface=dev, source=source, target=target)
             for name, (_, dev, _, source, target) in WANS.items()]
    return dict(namespace=state["namespaces"][ROUTER], paths=paths, vip=VIP, fqdn=FQDN, ping=str(PING))


def launch_monitor(state, args):
    archive = INSTALL.with_name("monitor.pyz")
    trusted(archive)
    context = monitor_context(state)
    argv = [*DROP, "/usr/bin/python3", "-I", str(archive)]
    for key in ("interval", "timeout", "latency_ms", "loss_percent", "rounds"):
        value = getattr(args, key)
        if value is not None:
            argv.extend(("--" + key.replace("_", "-"), str(value)))
    # Enter under the lifecycle lock. exec releases its close-on-exec fd before the observer starts.
    fd = os.open(HANDLES / ROUTER, os.O_RDONLY)
    try:
        st = os.fstat(fd)
        require([st.st_dev, st.st_ino] == context["namespace"], "Router handle changed")
        os.setns(fd, os.CLONE_NEWNET)
    finally:
        os.close(fd)
    os.chdir("/")
    os.execve(argv[0], argv, {**ENV, "NETPILOT_MONITOR": json.dumps(context)})


def dispatch(args):
    state = load()
    handles(state)
    action = args.action
    if action == "test-rollback":
        require(state is None, "Rollback trial requires an absent lab")
        try:
            setup(rollback_trial=True)
        except RollbackTrial:
            handles(None)
            require(not RUN.exists(), "Runtime files survived rollback")
            return {"rollback": "verified after veth creation"}
        raise LabError("Rollback trial did not run")
    if action == "setup":
        setup()
        return {"phase": "ready"}
    if action == "cleanup":
        cleanup(state)
        return {"phase": "absent"}
    if not state and action in ("status", "stop"):
        return {"phase": "absent"}
    require(state, "Lab is absent. Run setup first.")
    check_links(state)
    if action == "status" and state["phase"] != "ready":
        return state
    require(state["phase"] == "ready", "Incomplete lifecycle operation. Inspect status and run cleanup.")
    if action == "monitor":
        # Probe route availability is a measurement, including when a connected path is absent.
        launch_monitor(state, args)
    if action in ("stop-controller", "request-failback"):
        reg = state.get("controller")
        require(reg and living(reg["worker"]), "No running controller")
        if action == "request-failback":
            reg["manual"] = True
            save(state)
            return {"request": "queued_for_next_round"}
        pid = reg["worker"]["pid"]
        fd = os.pidfd_open(pid)
        try:
            require(living(reg["worker"]) and ident(Path(f"/proc/{pid}/ns/net")) == state["namespaces"][ROUTER],
                    "Controller identity changed")
            signal.pidfd_send_signal(fd, signal.SIGTERM)
        finally:
            os.close(fd)
        return {"controller": "stopping"}
    wan = verify_config(state)
    if action == "client-watch":
        os.chdir("/")
        argv = inside(CLIENT, "/usr/bin/python3", "-I", str(INSTALL), "_client_watch", ordinary=True)
        if args.soak:
            argv.append("--soak")
        os.execve(argv[0], argv, ENV)
    if action == "status":
        return {"phase": state["phase"], "active": wan, "namespaces": state["namespaces"],
                "links": state["links"], "faults": state["faults"],
                "workers": {k: worker_detail(v) for k, v in state["workers"].items()}}
    if action == "start":
        start(state)
    elif action == "stop":
        known_users(state, (W1, W2))
        stop_workers(state)
    elif action == "stop-service":
        known_users(state, (WANS[args.wan][0],))
        key = f"{args.wan}/{args.service}"
        if key in state["workers"]:
            stop_workers(state, [key])
    elif action == "select":
        route_revision(state)
        return select_wan(args.wan)
    elif action == "outage":
        fault(state, args.wan, 0, 100)
    elif action == "restore":
        fault(state, args.wan, 0, 0)
    elif action == "impair":
        fault(state, args.wan, args.delay_ms, args.loss_percent)
    elif action == "reset":
        for path in WANS:
            fault(state, path, 0, 0)
        route_revision(state)
        select_wan("primary")
    elif action == "sample":
        return sample(args.target, 30)
    elif action == "check":
        return check(args.target)
    elif action == "capture":
        return capture()
    return {"completed": action}


@contextlib.contextmanager
def controller_lease():
    fd = os.open(RUN, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LabError("A controller already owns this lab session") from None
        yield
    finally:
        os.close(fd)


@contextlib.contextmanager
def lifecycle_lock():
    fd = os.open(INSTALL.parent, os.O_RDONLY | os.O_DIRECTORY)
    end = time.monotonic() + 4
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                require(time.monotonic() < end, "Lifecycle lock deadline expired")
                time.sleep(.025)
        yield
    finally:
        os.close(fd)


def simulation_transaction(state, msg):
    """Called only inside actuator_loop after identity checks and under the lifecycle lock."""
    require(state["controller"].get("simulation") is True, "Simulation disabled")
    require(set(msg) in ({"op"}, {"op", "profile", "deadline"}), "Unexpected simulation fields")
    require(not any(f.get("pending") for f in state["faults"].values()), "Incomplete fault journal")
    if "profile" in msg:
        profile = msg["profile"]
        require(type(profile) is dict and set(profile) == {"wan", "delay_ms", "loss_percent", "revision"},
                "Invalid profile")
        wan, delay, loss, rev = (profile[k] for k in ("wan", "delay_ms", "loss_percent", "revision"))
        require(wan in (*WANS, "all") and type(rev) is int and rev >= 0 and
                type(delay) is int and 0 <= delay <= 2000 and type(loss) is int and 0 <= loss <= 100
                and (wan != "all" or delay == loss == 0), "Invalid lab target or limits")
        if rev != state.get("fault_revision", 0):
            return dict(outcome="rejected", reason="fault_revision_changed")
        check_links(state)
        verify_config(state)
        require(type(msg["deadline"]) in (int, float) and
                0 < msg["deadline"] - time.monotonic() <= 6, "Expired simulation request")
        for target in (WANS if wan == "all" else [wan]):
            fault(state, target, delay, loss)
    profiles = {}
    for name in WANS:
        qdisc(state, name)
        item = state["faults"].get(name, {})
        profiles[name] = dict(delay_ms=item.get("delay_ms", 0), loss_percent=item.get("loss_percent", 0))
    return dict(outcome="confirmed" if "profile" in msg else "observed",
                simulation=dict(revision=state.get("fault_revision", 0), profiles=profiles))


def controller_transaction(state, msg):
    op = msg["op"]
    if op == "simulation":
        return simulation_transaction(state, msg)
    revision = state.get("route_revision", 0)
    current, lookup = verified_route()
    reply = dict(route=current, revision=revision, lookup=lookup, outcome="observed")
    if op in ("peek", "read"):
        if op == "read" and state["controller"].pop("manual", False):
            save(state)
            reply["manual"] = True
        return reply
    require(op == "select" and msg["target"] in WANS and msg["expected"] in WANS
            and msg["target"] != msg["expected"], "Invalid routing request")
    if current != msg["expected"] or revision != msg["revision"]:
        return {**reply, "outcome": "conflict"}
    check_links(state)
    verify_config(state)
    deadline = msg["deadline"]
    require(type(deadline) in (float, int) and 0 < deadline - time.monotonic() <= 4, "Expired decision")
    # Only the terminal can arm this fixed two-attempt trial. Consume a step
    # under the same lock and journal update as the normal revision counter.
    registration = state.get("controller", {})
    trial = registration.pop("actuator_trial", None)
    if trial == "refuse":
        registration["actuator_trial"] = "discard_ack"
    route_revision(state)
    try:
        if trial == "refuse":
            raise LabError("Acceptance trial: refused route write")
        if trial == "discard_ack":
            lookup = select_wan(msg["target"], discard_ack=True)
        else:
            lookup = select_wan(msg["target"])
        outcome, detail = "verified", None
    except (LabError, OSError, subprocess.SubprocessError) as exc:
        current, lookup = verified_route()
        outcome = "reconciled" if current == msg["target"] else "failed"
        detail = str(exc)
    return dict(route=msg["target"] if outcome == "verified" else current, lookup=lookup,
                revision=state["route_revision"], outcome=outcome, detail=detail,
                verified_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                verified_mono=time.monotonic())


def actuator_loop(channel, proc, registration):
    channel.settimeout(.3)
    while proc.poll() is None:
        try:
            data = channel.recv(1025)
        except socket.timeout:
            continue
        if not data:
            break
        token = COMMAND_DEADLINE.set(time.monotonic() + 6)
        try:
            with lifecycle_lock():
                state = load()
                handles(state)
                require(state and state["phase"] == "ready" and state["controller"]["worker"] == registration,
                        "Controller session changed")
                require(len(data) <= 1024, "Oversized request")
                reply = controller_transaction(state, json.loads(data))
        except (LabError, OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            reply = dict(route=None, revision=None, outcome="failed", detail=str(exc)[:300])
        finally:
            COMMAND_DEADLINE.reset(token)
        try:
            channel.sendall(json.dumps(reply).encode())
        except BrokenPipeError:
            break


def remove_api_socket(state):
    info = state.get("api_socket")
    if info:
        path = Path(f"/run/netpilot-api-{int(info['uid'])}.sock")
        if os.path.lexists(path):
            require(not path.is_symlink() and path.is_socket() and ident(path) == info["identity"],
                    "API socket identity changed")
            path.unlink()
        del state["api_socket"]
        save(state)


def api_listener(state, resources):
    uid = int(os.environ.get("SUDO_UID", "0"))
    require(uid > 0, "API mode requires an ordinary sudo operator")
    path = Path(f"/run/netpilot-api-{uid}.sock")
    listener = resources.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
    listener.bind(str(path))
    state["api_socket"] = {"uid": uid, "identity": ident(path)}
    save(state)
    path.chmod(0o600)
    os.chown(path, uid, -1)
    listener.listen(1)
    return listener


def serve_controller(args):
    require(not args.simulation or args.api, "Simulation requires --api")
    require(not args.test_actuator or (args.api and not args.simulation),
            "Actuator trial requires --api without simulation")
    # The privileged parent services one private inherited socket. The policy archive runs after DROP.
    with contextlib.ExitStack() as resources:
        server, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        resources.callback(server.close)
        resources.callback(child.close)
        with lifecycle_lock():
            state = load()
            handles(state)
            require(state and state["phase"] == "ready", "Controller requires a ready lab")
            resources.enter_context(controller_lease())
            old = state.get("controller", {}).get("worker")
            require(not old or not living(old), "Previous controller worker still running")
            check_links(state)
            verify_config(state)
            verify_ping()
            remove_api_socket(state)
            archive = INSTALL.with_name("controller.pyz")
            trusted(archive)
            context = {**monitor_context(state), "actuator_fd": child.fileno()}
            fds = [child.fileno()]
            if args.api:
                listener = api_listener(state, resources)
                fds.append(listener.fileno())
                context["simulation"] = args.simulation
                context["api_fd"] = listener.fileno()
            argv = inside(ROUTER, "/usr/bin/python3", "-I", str(archive), ordinary=True)
            for key, value in vars(args).items():
                if key in ("action", "api", "simulation", "test_actuator") or value is None or value is False:
                    continue
                argv.append("--" + key.replace("_", "-"))
                if value is not True:
                    argv.append(str(value))
            proc = subprocess.Popen(argv, cwd="/", env={**ENV, "NETPILOT_MONITOR": json.dumps(context)},
                                    pass_fds=tuple(fds), stdin=subprocess.DEVNULL)
            resources.callback(reap_controller, proc)
            child.close()
            registration = proc_record(proc.pid)
            state["controller"] = {"worker": registration, "simulation": args.simulation}
            if args.test_actuator:
                state["controller"]["actuator_trial"] = "refuse"
            save(state)
        try:
            actuator_loop(server, proc, registration)
            return proc.wait(timeout=3)
        finally:
            server.close()
            reap_controller(proc)
            with lifecycle_lock():
                state = load()
                if state and state.get("controller", {}).get("worker") == registration:
                    remove_api_socket(state)
                    del state["controller"]
                    save(state)


def reap_controller(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


def client_watch(soak=False):
    require(os.geteuid() == 65534 and ident(Path("/proc/self/ns/net")) == ident(HANDLES / CLIENT),
            "Client witness requires the unprivileged lab client")
    for _ in range(3600 if soak else 900):
        begin = time.monotonic()
        r = run("/usr/bin/curl", "-q", "--noproxy", "*", "--interface", "10.77.0.2", "--max-time", "0.8",
                "--silent", "--show-error", "--write-out", "\n%{http_code}", f"http://{VIP}:8080/health.txt",
                check=False, timeout=2)
        body, _, code = r.stdout.strip().rpartition("\n")
        print(json.dumps(dict(start=begin, end=time.monotonic(), http=code, wan=body.strip() or None,
                              ok=r.returncode == 0 and code == "200" and body.strip() in WANS)), flush=True)
        time.sleep(max(0, begin + 1 - time.monotonic()))


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "_http" and sys.argv[2] in WANS:
        serve_http(sys.argv[2])
        return
    if sys.argv[1:] in (["_client_watch"], ["_client_watch", "--soak"]):
        try:
            client_watch(soak=len(sys.argv) == 3)
        except BrokenPipeError:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return
    args = parser().parse_args()
    require(os.geteuid() == 0 and Path(__file__) == INSTALL and sys.flags.isolated,
            f"Use the root-owned installed helper at {INSTALL}")
    for path in [INSTALL, *INSTALL.parents]:
        trusted(path)
    os.umask(0o022)  # iproute2 may need to create the conventional searchable netns directory.
    if args.action == "controller":
        sys.exit(serve_controller(args))
    # Lock the permanent installation directory so final cleanup can remove all runtime files.
    fd = os.open(INSTALL.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if args.action in ("setup", "sample", "check", "capture", "monitor"):
            verify_ping()
        print(json.dumps(dispatch(args), sort_keys=True))
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, LabError, subprocess.SubprocessError) as exc:
        sys.exit(f"netpilot-lab: {exc}")
