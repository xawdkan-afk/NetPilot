"""Isolated browser fixtures by default. Only --live opts into real WSL lab operations."""
import argparse
from contextlib import closing
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from phase4_live import api, expect, lab, main, until
from phase5b_browser import browser


def degrade(client, effective):
    lab("impair", "backup", "--delay-ms", "250")
    try:
        degraded = until(client, "status", lambda s: not s["stale"] and
                         s["wans"]["backup"]["state"] == "degraded" and
                         "icmp.latency_threshold" in s["wans"]["backup"]["reasons"])
        expect(degraded["active_route"] == "primary", "Unexpected route during standby delay")
        print("Measured standby delay", degraded["wans"]["backup"]["icmp"], flush=True)
    finally:
        lab("restore", "backup")
    until(client, "status", lambda s: not s["stale"] and
          (s["healthy_streak"] or {}).get("backup", 0) >= effective["policy"]["eligible"])


def synthetic(directory):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from test_phase4 import fixture, Store
    store = Store(directory / "netpilot.sqlite3", 30)
    with closing(store.db):
        for n in range(1, 55):
            frame = fixture(n, age=120-n*2)
            for name, w in frame["record"]["wans"].items():
                down = name == "primary" and 25 <= n <= 28
                delayed = name == "backup" and 10 <= n <= 12
                w.update(state="down" if down else "degraded" if delayed else "healthy",
                         reasons=["test.outage"] if down else [], transition=None)
                for probe in ("icmp", "dns", "http"):
                    w[probe]["status"] = "timeout" if down else "ok"
                w["icmp"].update(mean_rtt_ms=None if down else 250 if delayed else 15+n % 7,
                                 loss_percent=100 if down else 0)
                if n in (10, 13, 25, 29) or n < 9:
                    w["transition"] = {"from": "unknown", "to": w["state"]}
            if n == 38:
                frame["event"].update(reason="requested_failback", previous_route="backup",
                                      new_route="primary")
            elif n != 27:
                frame["event"].update(reason="retain_route", outcome="held")
            store.ingest(frame)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    if parser.parse_args().live:
        main(browser=lambda c: browser(c, "tests/history.mjs"), before_outage=degrade)
        print("PASS Phase 5C live acceptance")
    else:
        with TemporaryDirectory() as tmp:
            synthetic(Path(tmp))
            with api(Path(tmp)) as c:
                subprocess.run(["node", "tests/history.mjs", str(c.base_url), "--fixture"],
                               cwd="frontend", timeout=90, check=True)
