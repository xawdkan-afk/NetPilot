"""Opt-in unprivileged smoke check of the actual demo web processes."""
import os
from pathlib import Path
import subprocess
import tempfile

from lab import demo


def main():
    if os.geteuid() == 0 or os.path.lexists(f"/run/netpilot-api-{os.getuid()}.sock"):
        raise SystemExit("Use an ordinary account with the controller stopped")
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        with demo.web(directory) as children:
            demo.show_status()
            assert demo.status(5173)["laboratory"] == "absent"
            subprocess.run(["node", "tests/demo.mjs"], cwd=demo.ROOT / "frontend",
                           input=(directory / "operator.token").read_bytes(), timeout=90, check=True)
            demo.running(children)
        assert all(p.poll() is not None for p in children.values())
        print("PASS both local servers exited")


if __name__ == "__main__":
    main()
