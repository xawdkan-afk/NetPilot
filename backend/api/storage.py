"""SQLite transactions shared by the HTTP handlers and the one controller connection."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone, timedelta
import json
import sqlite3
from threading import RLock
import time
from uuid import uuid4

from .models import Settings


def iso(dt=None):
    return (dt or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat(timespec="milliseconds")


SCHEMA = """
CREATE TABLE settings (id INTEGER PRIMARY KEY, at TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE frames (session TEXT, seq INTEGER, at TEXT NOT NULL, payload TEXT NOT NULL,
                     PRIMARY KEY(session,seq));
CREATE INDEX frame_time ON frames(at);
CREATE TABLE measurements (id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, seq INTEGER,
    wan TEXT, at TEXT NOT NULL, payload TEXT NOT NULL, UNIQUE(session,seq,wan));
CREATE INDEX sample_time ON measurements(at);
CREATE INDEX sample_path ON measurements(wan,at);
CREATE TABLE events (id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, seq INTEGER,
    at TEXT NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX event_time ON events(at);
CREATE INDEX event_kind ON events(kind,at);
CREATE TABLE actions (id TEXT PRIMARY KEY, session TEXT, kind TEXT, requested_at TEXT,
    expires REAL NOT NULL, outcome TEXT NOT NULL, result TEXT);
CREATE INDEX action_time ON actions(requested_at);
CREATE UNIQUE INDEX pending_action ON actions(kind) WHERE outcome IN ('requested','dispatched');
PRAGMA user_version=1;
"""


class Conflict(Exception):
    pass


class Store:
    def __init__(self, path, retention):
        self.lock = RLock()
        self.db = sqlite3.connect(path, timeout=1, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.path = path.absolute()
        self.retention = retention
        self.db.execute("PRAGMA journal_mode=WAL")
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            self.db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "COMMIT;")
            version = 1
        if version == 1:
            self.db.executescript("BEGIN IMMEDIATE; ALTER TABLE actions ADD COLUMN profile TEXT; "
                                  "PRAGMA user_version=2; COMMIT;")
        elif version != 2:
            raise ValueError("Unsupported NetPilot database version")
        with self.transaction() as db:
            if not db.execute("SELECT 1 FROM settings LIMIT 1").fetchone():
                initial = Settings.defaults(uuid4().hex)
                db.execute("INSERT INTO settings(at,payload) VALUES(?,?)", (iso(), initial.model_dump_json()))
        self.prune()

    @contextmanager
    def transaction(self):
        with self.lock, self.db:
            yield self.db

    def prune(self):
        cutoff = iso(datetime.now(timezone.utc) - timedelta(days=self.retention))
        with self.transaction() as db:
            for table in ("measurements", "events", "frames"):
                db.execute(f"DELETE FROM {table} WHERE at < ?", (cutoff,))
            db.execute("DELETE FROM actions WHERE requested_at < ?", (cutoff,))
            db.execute("DELETE FROM settings WHERE at < ? AND id < (SELECT max(id) FROM settings)", (cutoff,))

    def settings(self):
        with self.lock:
            row = self.db.execute("SELECT payload FROM settings ORDER BY id DESC LIMIT 1").fetchone()
            return json.loads(row[0])

    def pending(self):
        with self.lock:
            row = self.db.execute("SELECT id FROM actions WHERE outcome IN ('requested','dispatched') LIMIT 1").fetchone()
            return row[0] if row else None

    def update(self, value):
        with self.transaction() as db:
            if self.pending():
                raise Conflict("An operator action is pending")
            if value.revision != self.settings()["revision"]:
                raise Conflict("Configuration changed. Read the latest revision.")
            new = value.model_copy(update={"revision": uuid4().hex})
            db.execute("INSERT INTO settings(at,payload) VALUES(?,?)", (iso(), new.model_dump_json()))
            self.event(db, None, None, iso(), "configuration_requested", new.model_dump())
            return new.model_dump()

    @staticmethod
    def event(db, session, seq, at, kind, data):
        db.execute("INSERT INTO events(session,seq,at,kind,payload) VALUES(?,?,?,?,?)",
                   (session, seq, at, kind, json.dumps(data, allow_nan=False)))

    def latest(self, session=None):
        with self.lock:
            if session:
                row = self.db.execute("SELECT payload FROM frames WHERE session=? ORDER BY seq DESC LIMIT 1",
                                      (session,)).fetchone()
            else:
                row = self.db.execute("SELECT payload FROM frames ORDER BY rowid DESC LIMIT 1").fetchone()
            return json.loads(row[0]) if row else None

    def ingest(self, frame):
        session, seq, event = frame["session"], frame["seq"], frame["event"]
        at = event["timestamp"]
        record = frame["record"]
        # Keep raw readings once in measurements. Reconstruct the latest pair on demand.
        meta = {k:v for k,v in frame.items() if k != "record"}
        with self.transaction() as db:
            prev = db.execute("SELECT seq,payload FROM frames WHERE session=? ORDER BY seq DESC LIMIT 1",
                              (session,)).fetchone()
            if prev and prev["seq"] >= seq:
                return
            db.execute("INSERT INTO frames VALUES(?,?,?,?)", (session, seq, at, json.dumps(meta, allow_nan=False)))
            last = prev["seq"] if prev else 0
            if seq > last + 1:
                self.event(db, session, seq, at, "collection_gap", {"missing_frames": seq-last-1})
            if frame["revision"] and (not prev or frame["revision"] != json.loads(prev["payload"])["revision"]):
                self.event(db, session, seq, at, "configuration_applied", {"revision": frame["revision"]})
            if record:
                for name, w in record["wans"].items():
                    db.execute("INSERT INTO measurements(session,seq,wan,at,payload) VALUES(?,?,?,?,?)",
                               (session, seq, name, w["completed_at"], json.dumps(w, allow_nan=False)))
                    if w["transition"]:
                        self.event(db, session, seq, w["completed_at"], "health",
                                   {"wan": name, **w["transition"], "reasons": w["reasons"]})
            kind = event["event"]
            if event["outcome"] in ("verified", "reconciled"):
                kind = "failover" if event["reason"] == "active_unhealthy" else "failback"
            elif event["outcome"] in ("failed", "uncertain", "conflict", "unavailable"):
                kind = "routing_error"
            elif event["reason"] == "route_resynchronized":
                kind = "manual_route"
            if kind != "decision" or event["reason"] in ("neither_path_healthy", "unknown_health"):
                self.event(db, session, seq, at, kind, event)
            action = frame["action"]
            if action:
                if action.get("expired"):
                    result = "expired"
                elif action["kind"] == "simulate":
                    reply = action.get("simulation_result") or {}
                    result = reply.get("outcome")
                    if result not in ("confirmed", "rejected", "failed"):
                        result = "uncertain"
                    if result == "confirmed" and not reply.get("simulation"):
                        result = "uncertain"
                    self.finish(db, session, action["id"], result, reply)
                    return
                elif event["outcome"] in ("uncertain", "unavailable", "failed", "conflict"):
                    result = "failed" if event["outcome"] != "uncertain" else "uncertain"
                elif action["kind"] == "verify-route":
                    result = "confirmed" if event["new_route"] else "failed"
                elif kind == "failback" and event.get("operator_request"):
                    result = "confirmed"
                else:
                    result = "rejected"
                self.finish(db, session, action["id"], result, event)

    def samples(self, frame):
        with self.lock:
            rows = self.db.execute("SELECT wan,payload FROM measurements WHERE session=? AND seq=?",
                                   (frame["session"], frame["seq"]))
            return {row["wan"]:json.loads(row["payload"]) for row in rows}

    def action(self, key):
        with self.lock:
            row = self.db.execute("SELECT * FROM actions WHERE id=?", (key,)).fetchone()
            if row:
                return {**dict(row), "profile": json.loads(row["profile"]) if row["profile"] else None,
                        "result": json.loads(row["result"]) if row["result"] else None}

    def request(self, command, session, ttl):
        key = str(command.id)
        with self.transaction() as db:
            old = self.action(key)
            if old:
                if old["kind"] != command.kind or old["profile"] != command.model_dump()["profile"]:
                    raise Conflict("Action ID already used")
                return old
            if self.pending():
                raise Conflict("Another operator action is pending")
            try:
                db.execute("INSERT INTO actions VALUES(?,?,?,?,?,'requested',NULL,?)",
                           (key, session, command.kind, iso(), time.time()+ttl,
                            command.profile.model_dump_json() if command.profile else None))
            except sqlite3.IntegrityError as exc:
                raise Conflict("An action of this kind is already pending") from exc
            self.event(db, session, None, iso(), "operator_requested", command.model_dump(mode="json"))
            return self.action(key)

    def finish(self, db, session, key, outcome, result):
        changed = db.execute("UPDATE actions SET outcome=?,result=? WHERE id=? AND session=? "
                             "AND outcome IN ('requested','dispatched','uncertain')",
                             (outcome, json.dumps(result), key, session))
        if changed.rowcount:
            self.event(db, session, None, iso(), "operator_result", {"id": key, "outcome": outcome, "detail": result})

    def dispatch(self, session):
        with self.transaction() as db:
            pending = db.execute("SELECT * FROM actions WHERE outcome IN ('requested','dispatched') "
                                 "ORDER BY requested_at").fetchall()
            for row in pending:
                if time.time() >= row["expires"] or (session and session != row["session"]):
                    result = "expired" if row["outcome"] == "requested" else "uncertain"
                    self.finish(db, row["session"], row["id"], result, {"reason": "deadline_or_session_change"})
            if not session:
                return None
            if db.execute("SELECT 1 FROM actions WHERE outcome='dispatched'").fetchone():
                return None
            row = db.execute("SELECT id,kind,expires,profile FROM actions WHERE outcome='requested' AND session=? "
                             "ORDER BY requested_at LIMIT 1", (session,)).fetchone()
            if row:
                db.execute("UPDATE actions SET outcome='dispatched' WHERE id=?", (row["id"],))
                return {**dict(row), "profile": json.loads(row["profile"]) if row["profile"] else None}

    def history(self, table, start, end, limit, cursor, value):
        column = {"measurements":"wan", "events":"kind"}[table]
        sql = f"SELECT * FROM {table} WHERE at>=? AND at<?"
        args = [start, end]
        if cursor is not None:
            sql += " AND id<?"
            args.append(cursor)
        if value:
            sql += f" AND {column}=?"
            args.append(value)
        with self.lock:
            rows = self.db.execute(sql+" ORDER BY id DESC LIMIT ?", (*args, limit+1)).fetchall()
        items = [{**dict(row), "payload":json.loads(row["payload"])} for row in rows[:limit]]
        return dict(items=items, next_cursor=items[-1]["id"] if len(rows)>limit else None, start=start, end=end)

    def report(self, start, end):
        # Keep the full-period scan off the collector lock and read one WAL snapshot.
        with closing(sqlite3.connect(self.path.as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
            deadline = time.monotonic() + 15
            db.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            rows = db.execute("""
                SELECT wan,count(*) samples,min(at) first_at,max(at) last_at,
                sum(json_extract(payload,'$.state')='healthy') healthy,
                sum(json_extract(payload,'$.state')='degraded') degraded,
                sum(json_extract(payload,'$.state')='down') down,
                sum(json_extract(payload,'$.state')='unknown') unknown,
                min(json_extract(payload,'$.icmp.mean_rtt_ms')) min_rtt_ms,
                max(json_extract(payload,'$.icmp.mean_rtt_ms')) max_rtt_ms,
                avg(json_extract(payload,'$.icmp.mean_rtt_ms')) mean_rtt_ms,
                avg(json_extract(payload,'$.icmp.loss_percent')) mean_loss_percent,
                count(*)-count(json_extract(payload,'$.icmp.mean_rtt_ms')) missing_rtt,
                count(*)-count(json_extract(payload,'$.icmp.loss_percent')) missing_loss
                FROM measurements WHERE at>=? AND at<? GROUP BY wan""", (start,end)).fetchall()
            counts = dict(db.execute("SELECT kind,count(*) FROM events WHERE at>=? AND at<? GROUP BY kind",
                                          (start,end)))
            failed = db.execute("SELECT count(*) FROM events WHERE at>=? AND at<? AND kind='operator_result' "
                                     "AND json_extract(payload,'$.outcome')!='confirmed'", (start,end)).fetchone()[0]
        return dict(start=start, end=end, wans={r["wan"]:dict(r) for r in rows},
                    event_count=sum(counts.values()), switches=counts.get("failover",0)+counts.get("failback",0),
                    failed_actions=failed, collection_gaps=counts.get("collection_gap",0))
