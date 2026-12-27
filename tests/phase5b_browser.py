"""Run from the repository root. Only --live opts in to the Phase 4 WSL lab trial."""
import argparse
from contextlib import contextmanager
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from phase4_live import api, main


@contextmanager
def browser(client, script="tests/live.mjs"):
    proc = subprocess.Popen(["node", script, str(client.base_url)], cwd="frontend")

    def verify():
        if proc.wait(timeout=15):
            raise RuntimeError("Dashboard witness failed")

    try:
        yield verify
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Use the installed lab helper and controller")
    if parser.parse_args().live:
        main(browser=browser)
        print("PASS Phase 5B live acceptance")
    else:
        with TemporaryDirectory() as tmp, api(Path(tmp)) as c:
            subprocess.run(["node", "tests/browser.mjs", str(c.base_url)],
                           cwd="frontend", timeout=90, check=True)
