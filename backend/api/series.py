"""Bounded chart projection of existing rows. Never synthesize a measurement."""
from contextlib import closing
from datetime import datetime
import json
import sqlite3
import time


def series(path, start, end, bins, wan=None):
    # A separate read snapshot keeps the collector lock free during a long range scan.
    origin = datetime.fromisoformat(start)
    width = (datetime.fromisoformat(end) - origin).total_seconds() / bins
    kept = {}
    previous = {}
    segments = {}
    states = {}
    deadline = time.monotonic() + 15
    sql = "SELECT * FROM measurements WHERE at>=? AND at<?"
    args = [start, end]
    if wan:
        sql += " AND wan=?"
        args.append(wan)
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
        for row in db.execute(sql+" ORDER BY at,id", args):
            name = row["wan"]
            at = datetime.fromisoformat(row["at"])
            bucket = int((at-origin).total_seconds() / width)
            sample = json.loads(row["payload"])
            prev = previous.get(name)
            gap = not prev or prev["session"] != row["session"] or prev["seq"]+1 != row["seq"]
            previous[name] = row
            item = dict(row, payload=sample)
            if gap or states.get(name) != sample["state"]:
                segments[name] = segments.get(name, 0)+1
            states[name] = sample["state"]
            item["health_segment"] = segments[name]
            group = kept.setdefault((name, bucket), {})
            group.setdefault("first", item)
            group["last"] = item
            group.setdefault(sample["state"], item)
            for metric in ("mean_rtt_ms", "loss_percent"):
                value = sample["icmp"][metric]
                key = (name, metric)
                # Segment IDs let clients distinguish deliberate reduction from missing data.
                if gap or value is None:
                    segments[key] = segments.get(key, 0)+1
                item[metric+"_segment"] = segments[key]
                if value is None:
                    group.setdefault(metric+"missing", item)
                    continue
                for prefix, sign in (("min", 1), ("max", -1)):
                    old = group.get(prefix+metric)
                    if old is None or sign*value < sign*old["payload"]["icmp"][metric]:
                        group[prefix+metric] = item

    unique = {r["id"]: r for group in kept.values() for r in group.values()}
    return dict(items=sorted(unique.values(), key=lambda r: -r["id"]),
                next_cursor=None, start=start, end=end)
