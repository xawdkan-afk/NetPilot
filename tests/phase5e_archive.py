"""Replay only actual archived Phase 2 observations in a temporary SQLite database."""
from contextlib import closing
import csv
import json
from pathlib import Path
from statistics import mean
import subprocess
import sys
from tempfile import TemporaryDirectory

from phase4_live import api, expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.api.storage import Store


def replay(directory):
    store = Store(directory / "netpilot.sqlite3", 30)
    samples = []
    session = 0
    with closing(store.db), store.transaction() as db:
        for line in Path("var/phase2-live.log").read_text().splitlines():
            if not line.startswith("measurement "):
                continue
            record = json.loads(line.removeprefix("measurement "))
            n = record["round"]
            if n == 1:
                session += 1
            key = f"phase2-observer-{session}"
            for wan, w in record["wans"].items():
                samples.append(w)
                db.execute("INSERT INTO measurements(session,seq,wan,at,payload) VALUES(?,?,?,?,?)",
                           (key, n, wan, w["completed_at"], json.dumps(w)))
                if w["transition"]:
                    store.event(db, key, n, w["completed_at"], "health",
                                dict(wan=wan, reasons=w["reasons"], **w["transition"]))
    with api(directory) as client:
        subprocess.run(["node", "tests/final.mjs", str(client.base_url), "archive"],
                       cwd="frontend", check=True, timeout=90)
    folder = Path("var/phase5e/recorded")
    report = json.loads((folder/"summary.json").read_text())
    with (folder/"measurements.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    expect(len(rows) == len(samples) == 50, "Coverage mismatch")
    for name in ("primary", "backup"):
        w = report["wans"][name]
        readings = [s for s in samples if s["name"] == name]
        for field, column in (("mean_rtt_ms", "mean_rtt_ms"), ("loss_percent", "mean_loss_percent")):
            values = [s["icmp"][field] for s in readings if s["icmp"][field] is not None]
            expect(abs(w[column]-mean(values)) < 1e-9, "Incorrect aggregate")
            exported = [float(r[field]) for r in rows if r["wan"] == name and r[field]]
            expect(exported == values[::-1], "CSV value mismatch")
        for state in ("healthy", "degraded", "down", "unknown"):
            expect(w[state] == sum(s["state"] == state for s in readings), "State count mismatch")
    print("PASS archived observations and exports")


if __name__ == "__main__":
    with TemporaryDirectory() as path:
        replay(Path(path))
