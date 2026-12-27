"""Foreground WSL demonstration. Only fixed commands reach the installed helper."""
import argparse
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import io
import json
import os
from pathlib import Path
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import zipapp
from zipfile import BadZipFile, ZipFile

ROOT = Path(__file__).resolve().parents[1]
INSTALL = Path("/usr/local/lib/netpilot")
HELPER = INSTALL / "netpilot-lab"
DATA = ROOT / "var/demo"
HOST = "127.0.0.1"
SUDO = ["/usr/bin/sudo", "--", str(HELPER)]
ARCHIVES = {"controller": ("controller", "monitoring"), "monitor": ("monitoring",)}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def archive(name):
    buf = io.BytesIO()
    packages = ARCHIVES[name]
    zipapp.create_archive(ROOT / "backend", target=buf, main=packages[0] + ".cli:main",
                          filter=lambda p: p.parts[0] in packages and
                          (len(p.parts) == 1 or p.suffix == ".py"))
    return buf.getvalue()


def matches(name):
    path = INSTALL / (name + ".pyz")
    if not path.is_file():
        return False
    with ZipFile(path) as actual, ZipFile(io.BytesIO(archive(name))) as expected:
        return (sorted(actual.namelist()) == sorted(expected.namelist()) and
                all(actual.read(f) == expected.read(f) for f in expected.namelist()))


def check():
    import fastapi
    import uvicorn
    for command in ("node", "npm", "sudo", "ip", "tc", "ping", "dig", "curl", "tcpdump",
                    "dnsmasq", "setpriv", "nsenter", "sysctl", "timeout"):
        require(shutil.which(command), f"Missing {command}. See docs/INSTALL.md.")
    node = subprocess.check_output(["node", "-v"], timeout=5, text=True).strip()
    print(f"Python {sys.version.split()[0]}  FastAPI {fastapi.__version__}  Uvicorn {uvicorn.__version__}  Node {node}")
    require(sys.version_info >= (3, 12) and node.startswith("v24."), "Use Python 3.12+ and Node 24.")
    require((ROOT / "frontend/node_modules/vite/bin/vite.js").is_file() and
            (ROOT / "frontend/dist/index.html").is_file(), "Run npm ci and npm run build in frontend.")
    for path in (*INSTALL.parents, INSTALL, HELPER, INSTALL / "ping", INSTALL / "controller.pyz"):
        info = path.lstat()
        require(info.st_uid == 0 and not info.st_mode & 0o022 and not path.is_symlink(),
                f"Unexpected installation owner, permissions or symlink at {path}")
    require(HELPER.read_bytes() == (ROOT / "lab/netpilot_lab.py").read_bytes() and
            os.access(HELPER, os.X_OK), "Installed helper differs. Review docs/INSTALL.md.")
    ping = INSTALL / "ping"
    require(ping.read_bytes() == Path("/usr/bin/ping").read_bytes() and
            ping.stat().st_mode & 0o7777 == 0o755 and "security.capability" not in os.listxattr(ping),
            "Review the installed ping copy.")
    require(matches("controller"), "Installed controller archive differs. Review docs/INSTALL.md.")
    if not matches("monitor"):
        print("Optional standalone monitor differs or is missing. Demo uses the verified controller bundle.")
    print("Demo files checked. Live network and sudo access still require a rehearsal.")


def lab(action):
    require(action in {"status", "setup", "start", "capture", "stop-controller", "cleanup"},
            "Unsupported lab operation")
    result = subprocess.run([*SUDO, action], check=True, stdout=subprocess.PIPE,
                            text=True, timeout=120)
    return json.loads(result.stdout)


def status(port=8000):
    conn = HTTPConnection(HOST, port, timeout=2)
    try:
        conn.request("GET", "/api/status")
        response = conn.getresponse()
        require(response.status == 200, f"Status returned HTTP {response.status}")
        return json.load(response)
    finally:
        conn.close()


def show_status():
    try:
        data = status()
    except ConnectionRefusedError:
        sys.exit("API offline on 127.0.0.1:8000. Use the installed helper's status to check the lab.")
    keys = ("laboratory", "controller", "monitoring", "storage", "session", "round",
            "observed_at", "stale", "active_route", "hold_remaining_s", "pending_action")
    summary = {k: data[k] for k in keys}
    if not data["stale"]:
        summary["health"] = {k: v["state"] for k, v in data["wans"].items()}
    print(json.dumps(summary, indent=2))


def running(children):
    for name, proc in children.items():
        require(proc.poll() is None, f"{name} exited with code {proc.returncode}")


def close_web(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
            raise


@contextmanager
def web(directory):
    """Serve the built dashboard and its loopback proxy. Reap only our own children."""
    children = {}
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((HOST, 5173))
    with ExitStack() as stack:
        def launch(name, args, **options):
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, process_group=0, **options)
            stack.callback(close_web, proc)
            children[name] = proc

        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((HOST, 8000))
            listener.listen()
            launch("API", [sys.executable, "-m", "uvicorn", "backend.api.app:app",
                           "--fd", str(listener.fileno()), "--log-level", "warning",
                           "--timeout-graceful-shutdown", "3"], cwd=ROOT,
                   pass_fds=(listener.fileno(),), env={**os.environ, "NETPILOT_DATA": str(directory)})
        launch("Dashboard", ["node", "node_modules/vite/bin/vite.js", "preview", "--host", HOST,
                             "--port", "5173", "--strictPort", "--logLevel", "warn"], cwd=ROOT / "frontend")
        end = time.monotonic() + 20
        while time.monotonic() < end:
            running(children)
            try:
                status()
                status(5173)
            except (OSError, HTTPException):
                time.sleep(.15)
                continue
            running(children)
            yield children
            return
        raise RuntimeError("Loopback API or dashboard proxy did not start")


def verify_identity(namespaces):
    actual = lab("status")
    require(actual.get("phase") == "ready" and actual.get("namespaces") == namespaces,
            "Lab identity changed. Stop and inspect before cleanup.")


@contextmanager
def laboratory():
    require(lab("status") == {"phase": "absent"}, "Existing lab left untouched. See docs/DEMO.md.")
    # Setup owns rollback on failure. A failed setup never authorizes a second cleanup.
    require(lab("setup") == {"phase": "ready"}, "Check lab setup")
    namespaces = lab("status")["namespaces"]
    require(len(namespaces) == 4, "Incomplete namespace inventory")
    try:
        lab("start")
        yield namespaces
    finally:
        verify_identity(namespaces)
        require(lab("cleanup") == lab("status") == {"phase": "absent"} and
                not os.path.lexists(f"/run/netpilot-api-{os.getuid()}.sock"), "Check lab cleanup")
        print("Lab absent. Helper verified host routes and interfaces against setup.")


@contextmanager
def controller(namespaces, folder):
    with (folder / "controller.jsonl").open("x+b") as out:
        proc = subprocess.Popen(["/usr/bin/sudo", "-n", *SUDO[1:], "controller", "--api", "--simulation"],
                                stdout=out, stdin=subprocess.DEVNULL, process_group=0)
        try:
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                running({"Controller": proc})
                line = os.pread(out.fileno(), 8192, 0)
                if b"\n" in line:
                    first = json.loads(line.splitlines()[0])
                    require(first["event"] == "startup" and first["euid"] == 65534 and
                            first["new_route"] == "primary", "Unexpected controller startup")
                    data = status()
                    if data["session"] == first["session"] and not data["stale"] and data["simulation"]:
                        yield proc
                        return
                time.sleep(.2)
            raise RuntimeError("No fresh simulation round from this controller")
        finally:
            if proc.poll() is None:
                verify_identity(namespaces)
                if proc.poll() is None:
                    lab("stop-controller")
            code = proc.wait(timeout=15)
            if sys.exception() is None:
                require(code == 0, f"Controller exited with code {code}")


def demo():
    require(sys.stdin.isatty(), "Use an interactive Ubuntu terminal")
    check()
    require(not os.path.lexists(f"/run/netpilot-api-{os.getuid()}.sock"), "Operator socket already exists")
    stopped = False

    def stop(*_):
        nonlocal stopped
        stopped = True

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, stop)
    with web(DATA) as children:
        require(status()["laboratory"] == "absent", "Lab already present. See docs/DEMO.md.")
        if stopped:
            return
        with laboratory() as namespaces:
            folder = Path(tempfile.mkdtemp(prefix="run-", dir=DATA))
            print(f"Session evidence in {folder.relative_to(ROOT)}", flush=True)
            with controller(namespaces, folder) as worker:
                children["Controller"] = worker
                print("Open http://127.0.0.1:5173/  •  Private token file var/demo/operator.token")
                print("Type status, capture or stop followed by Enter. Ctrl+C also requests shutdown.")
                while not stopped:
                    running(children)
                    if not select.select([sys.stdin], [], [], .5)[0]:
                        continue
                    line = sys.stdin.readline()
                    if not line or line.strip() == "stop":
                        break
                    if line.strip() == "status":
                        show_status()
                    elif line.strip() == "capture":
                        try:
                            result = lab("capture")
                        except subprocess.CalledProcessError:
                            print("Capture failed. Check the selected WAN and lab status before retrying.")
                            continue
                        print(json.dumps(result, indent=2))
                        with (folder / "captures.jsonl").open("a") as log:
                            log.write(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(),
                                                      monotonic=time.monotonic(), **result)) + "\n")
                    else:
                        print("Available commands are status, capture and stop.")
    print("API and dashboard stopped.")


def main():
    require(os.geteuid() != 0, "Run as the ordinary WSL operator.")
    parser = argparse.ArgumentParser(prog="./netpilot", description=__doc__)
    parser.add_argument("command", choices=["check", "start", "status", "package"])
    parser.add_argument("directory", nargs="?", type=Path)
    args = parser.parse_args()
    if args.command == "package":
        require(args.directory, "Specify an empty staging directory.")
        for name in ARCHIVES:
            with (args.directory / (name + ".pyz")).open("xb") as out:
                out.write(archive(name))
    else:
        require(args.directory is None, "Unexpected extra argument")
        {"check": check, "start": demo, "status": show_status}[args.command]()


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, HTTPException, subprocess.SubprocessError,
            ImportError, BadZipFile, ValueError, KeyError) as error:
        while error is not None:
            print(f"NetPilot: {error}", file=sys.stderr)
            error = error.__context__
        sys.exit("See docs/DEMO.md for recovery.")
