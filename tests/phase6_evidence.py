"""Phase 6 checks over real controller traces, read-only SQLite and client observations."""
from collections import Counter
from datetime import datetime, timezone
import json
from statistics import fmean

from phase1_live import expect

PATHS = {"primary": ("r-w1", "10.77.1.2"), "backup": ("r-w2", "10.77.2.2")}
SOAK = 1800
SWITCH = ("verified", "reconciled")


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def lookup(row, wan):
    expect((row.get("dev"), row.get("gateway")) == PATHS[wan] and
           row.get("dst") == "192.0.2.80" and row.get("from") == "10.77.0.2" and
           row.get("iif") == "r-lan", f"Wrong forwarded lookup for {wan}: {row}")


def forwarding(result, wan):
    other, = set(PATHS) - {wan}
    flow = result["capture"]
    http = result["client_result"]
    expect(result["active"] == wan and http["http_body"] == wan and http["http_status"] == 200
           and http["dns_A"] == "192.0.2.80" and http["received"] == http["sent"] == 2
           and flow[wan]["count"] > 0 and flow[other]["count"] == 0, f"Forwarding mismatch: {result}")
    return dict(wan=wan, packets={w: flow[w]["count"] for w in PATHS}, http=http["http_status"])


def continuity(rows, begin, end):
    """Include in-flight requests. Bound a failed run by the adjacent successful completions."""
    before = [r for r in rows if r["end"] <= begin and r["ok"]]
    expect(before, "No successful client baseline")
    last = before[-1]["end"]
    window = [r for r in rows if last < r["end"] <= end]
    expect(window and window[-1]["ok"], "No successful client observation after interruption")
    gaps = []
    failed = 0
    for r in window:
        if r["ok"]:
            if failed:
                gaps.append(r["end"] - last)
            failed, last = 0, r["end"]
        else:
            failed += 1
    successes = sum(r["ok"] for r in window)
    return dict(successful=successes, failed=len(window)-successes,
                max_success_gap_with_failure_s=round(max(gaps, default=0), 3))


def soak_checks(rounds, requests):
    start, end = rounds[0]["completed_mono"], rounds[-1]["completed_mono"]
    expect(end-start >= SOAK, "Short baseline")
    for e in rounds:
        expect(e["outcome"] == "held" and e["new_route"] == e["previous_route"] == "primary"
               and e["states"] == dict.fromkeys(PATHS, "healthy"), f"Baseline deviation: {e}")
    expect(all(b["session"] == a["session"] and b["round"] == a["round"] + 1 and
               0 < b["completed_mono"] - a["completed_mono"] <= 10
               for a, b in zip(rounds, rounds[1:])), "Baseline collection discontinuity")
    sample = [r for r in requests if start <= r["start"] <= end]
    expect(sample and sample[0]["start"] - start < 2 and end - sample[-1]["start"] < 2 and
           all(0 < b["start"]-a["start"] < 2 for a, b in zip(sample, sample[1:])),
           "Missing baseline witness coverage")
    expect(all(r["ok"] and r["http"] == "200" and r["wan"] == "primary" for r in sample),
           "Failed or misrouted baseline request")
    return dict(start_mono=start, end_mono=end, seconds=end-start, rounds=len(rounds),
                successful=len(sample), failed=0, unexpected_switches=0, session=rounds[0]["session"],
                first_round=rounds[0]["round"], last_round=rounds[-1]["round"])


def stats(db, session, first, last):
    result = {}
    for wan in PATHS:
        rows = [json.loads(row[0]) for row in db.execute(
            "SELECT payload FROM measurements WHERE session=? AND wan=? AND seq BETWEEN ? AND ? ORDER BY seq",
            (session, wan, first, last))]
        expect(len(rows) == last-first+1, "Missing measurements")
        rtt = [r["icmp"]["mean_rtt_ms"] for r in rows if r["icmp"]["mean_rtt_ms"] is not None]
        loss = [r["icmp"]["loss_percent"] for r in rows if r["icmp"]["loss_percent"] is not None]
        result[wan] = dict(samples=len(rows), health=dict(Counter(r["state"] for r in rows)),
                           mean_rtt_ms=fmean(rtt) if rtt else None, max_rtt_ms=max(rtt, default=None),
                           missing_rtt=len(rows)-len(rtt), missing_loss=len(rows)-len(loss),
                           mean_loss_percent=fmean(loss) if loss else None, max_loss_percent=max(loss, default=None))
    return result


def event_row(db, event, kind):
    found = db.execute("SELECT id,payload FROM events WHERE session=? AND seq=? AND kind=?",
                       (event["session"], event["round"], kind)).fetchall()
    expect(len(found) == 1, f"Expected one {kind} event in round {event['round']}")
    key, payload = found[0]
    stored = json.loads(payload)
    expect(all(event[k] == value for k, value in stored.items()) and stored["outcome"] == event["outcome"],
           f"Conflicting event {key}")
    return key


def audit(db, traces, linked):
    """Compare every emitted decision with committed frames, not just the last API status."""
    recorded = {(s, n): json.loads(payload) for s, n, payload in db.execute(
        "SELECT session,seq,payload FROM frames")}
    seen = set()
    expected_ids = []
    previous = {}
    for trace in traces:
        session, seq = trace["session"], trace.get("round", 0)
        key = session, seq
        expect(key in recorded and key not in seen and seq == previous.get(session, -1)+1,
               f"Missing or duplicate controller frame {key}")
        seen.add(key)
        previous[session] = seq
        frame = recorded[key]
        expect(all(trace[k] == v for k,v in frame["event"].items()), f"Decision mismatch {key}")
        if not seq:
            continue
        rows = {w: json.loads(p) for w,p in db.execute(
            "SELECT wan,payload FROM measurements WHERE session=? AND seq=?", key)}
        expect(set(rows) == set(PATHS) and {w:r["state"] for w,r in rows.items()} == trace["measured"],
               f"Unmatched measurements {key}")
        for r in rows.values():
            if r["state"] == "down":
                expect(r["icmp"]["loss_percent"] == 100 and r["icmp"]["mean_rtt_ms"] is None,
                       "Missing outage evidence")
        outcome = trace["outcome"]
        if outcome in SWITCH:
            kind = "failover" if trace["reason"] == "active_unhealthy" else "failback"
        elif outcome == "failed":
            kind = "routing_error"
        elif trace["reason"] == "route_resynchronized":
            kind = "manual_route"
        else:
            expect(outcome == "held" and trace["previous_route"] == trace["new_route"],
                   f"Unaccounted route change {key}")
            continue
        expected_ids.append(event_row(db, trace, kind))
    expect(seen == set(recorded), "Unmatched database frames")
    counts = dict(db.execute("SELECT kind,count(*) FROM events GROUP BY kind"))
    actual_ids = [i for i, in db.execute("SELECT id FROM events WHERE kind IN "
                  "('manual_route','failover','failback','routing_error') ORDER BY id")]
    expect(expected_ids == actual_ids == linked, "Unmatched routing events or packet evidence")
    expect(not counts.get("collection_gap") and counts.get("startup") == 2 and
           counts.get("failover") == 7 and counts.get("failback") == 4 and
           counts.get("routing_error") == 1 and counts.get("manual_route") == 3 and
           counts.get("operator_requested") == counts.get("operator_result") == 1,
           f"Unexpected event totals: {counts}")
    return dict(events=counts, collection_gaps=0, rounds_by_session=previous, matched_event_ids=actual_ids)


def metric(value):
    return "—" if value is None else f"{value:.3f}"


def render(summary):
    lines = ["# NetPilot reliability validation", "", f"**{summary['status']}** · {summary['started_utc']}", "",
             "| Trial | Detection (s) | Failover (s) | Auto return (s) | Failed HTTP | Largest success gap (s) |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for c in summary["cycles"]:
        lines.append(f"| {c['trial']} | {c['detection_s']} | {c['failover']['route_s']} | "
                     f"{c.get('failback', {}).get('route_s', '—')} | {c['client']['failed']} | "
                     f"{c['client']['max_success_gap_with_failure_s']} |")
    lines += ["", "Times start at the acknowledged fault or restore. Detection ends at the first bad round. "
              "Switch times end at kernel verification. The client gap bounds failed one-second HTTP samples. "
              "Backup recovery retains the preferred primary.", ""]
    if summary["cycles"]:
        lines += ["## Impaired path measurements", "",
                  "The window starts with the first down round and ends at the verified return or "
                  "sixth healthy standby round. Mean RTT excludes missing values.", "",
                  "| Trial | WAN | Recovery detection (s) | Mean RTT (ms) | Missing RTT | Mean loss (%) | Peak loss (%) |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
        for c in summary["cycles"]:
            wan = c["impaired_wan"]
            m = c["measurements"][wan]
            lines.append(f"| {c['trial']} | {wan} | {c['recovery_detection_s']} | {metric(m['mean_rtt_ms'])} | "
                         f"{m['missing_rtt']} | {metric(m['mean_loss_percent'])} | {m['max_loss_percent']} |")
        lines.append("")
        lines += ["## Verified forwarding", "",
                  "| Trial | Route | Event | Round | HTTP after trigger (s) | Primary packets | Backup packets |",
                  "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
        for cycle in summary["cycles"]:
            for kind in ("failover", "failback"):
                if kind not in cycle:
                    continue
                sw = cycle[kind]
                cap = sw["capture"]
                lines.append(f"| {cycle['trial']} {kind} | {sw['lookup']['dev']} | {sw['event_id']} | "
                             f"{sw['round']} | {sw['client_s']} | {cap['packets']['primary']} | "
                             f"{cap['packets']['backup']} |")
        lines += ["", "Each row requires an HTTP 200 response identifying the verified path, "
                  "a forwarded kernel lookup and a matching SQLite event. Manual backup setup is excluded.", ""]
    if "dual" in summary:
        d = summary["dual"]
        lines.append(f"Both WANs were impaired together for {d['overlap_s']:.3f} s. "
                     f"Event {d['event_id']} retained primary. The client recorded {d['client']['failed']} failures.")
    if "restart" in summary:
        r = summary["restart"]
        lines.append(f"Restart during backup outage retained primary. The measured gap between controller "
                     f"observations across sessions was {r['observation_gap_s']:.3f} s.")
    if "actuator" in summary:
        a = summary["actuator"]
        lines.append(f"Event {a['event_id']} refused a write. After {a['retry_s']:.3f} s the retry discarded "
                     f"the write acknowledgement and verified the route by read-back (event {a['reconciled_event']}).")
    if "soak" in summary:
        s = summary["soak"]
        lines += ["", "## Baseline", "", f"Observed {s['seconds']:.3f} s across {s['rounds']} rounds. "
                  f"{s['successful']} HTTP requests succeeded, {s['failed']} failed. "
                  f"Unexpected switches — {s['unexpected_switches']}.", ""]
        for w, m in s["measurements"].items():
            lines.append(f"- {w.title()} mean RTT {metric(m['mean_rtt_ms'])} ms, mean loss {metric(m['mean_loss_percent'])}%.")
    if "audit" in summary:
        a = summary["audit"]
        lines += ["", f"Matched {a['events']['failover']} failovers and {a['events']['failback']} failbacks. "
                  f"Logged collection gaps — {a['collection_gaps']}.", ""]
    if "requests" in summary:
        r = summary["requests"]
        lines.append(f"Across the full run, {r['successful']} client HTTP requests succeeded and {r['failed']} failed.")
    if "cleanup" in summary:
        lines.append("Cleanup verified. Host inventory matched and no lab handles, service workers or API socket remained.")
    if "error" in summary:
        lines.extend([summary["error"], *summary.get("secondary", [])])
    return "\n".join(lines)+"\n"
