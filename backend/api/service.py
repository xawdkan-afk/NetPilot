"""Single controller connection and live status projection."""
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import sqlite3
import time

from .models import Sample, Settings
from .storage import Store


class Service:
    def __init__(self, directory, days, endpoint):
        self.store = Store(directory / "netpilot.sqlite3", days)
        self.endpoint = endpoint
        self.session = None
        self.connected = False
        self.storage_error = False
        self.last_prune = time.monotonic()

    def status(self):
        f = self.store.latest(self.session) if self.session else self.store.latest()
        samples = self.store.samples(f) if f else {}
        observed = f["event"]["timestamp"] if f else None
        route = f["event"]["new_route"] if f else None
        current = self.connected and f and f["session"] == self.session and not self.storage_error
        # Only the connected controller session shares this boot's monotonic clock.
        oldest = f.get("oldest_mono") if current else None
        stale = (oldest is None or len(samples) != 2 or
                 not 0 <= time.monotonic() - oldest < 2 * f["config"]["interval"])
        # Switch events contain pre-switch counters. Only report a fresh retained-route decision.
        decision = f["event"] if not stale and f["event"]["outcome"] == "held" else {}
        policy = f["policy"] if current else None
        backup = decision.get("healthy_streak", {}).get("backup")
        handles = sum(os.path.exists("/run/netns/"+name) for name in ("np-client","np-router","np-wan1","np-wan2"))
        lab = {0:"absent",4:"present"}.get(handles,"partial")
        controller = "offline"
        if self.connected:
            lab = "connected"
            controller = "starting" if not samples else ("stale" if stale else "running")
        with self.store.lock:
            latest_event = self.store.db.execute("SELECT max(id) FROM events").fetchone()[0]
        return dict(simulation=f.get("simulation") if not stale else None,
                    failback_block=f.get("failback_block", "Controller eligibility unavailable") if decision else "Awaiting a fresh decision",
                    saved_revision=self.store.settings()["revision"], pending_action=self.store.pending(),
                    latest_event_id=latest_event, laboratory=lab, controller=controller, storage="error" if self.storage_error else "ok",
                    monitoring=("stale" if samples else "unavailable") if stale else "live",
                    active_route=None if stale else route, last_route=route, observed_at=observed,
                    wans=samples, stale=bool(stale), session=self.session if self.connected else None,
                    round=f["seq"] if f else None, applied_revision=f["revision"] if current else None,
                    policy=policy, interval_s=f["config"]["interval"] if current else None,
                    unhealthy_streak=decision.get("unhealthy_streak"),
                    backup_qualified=None if backup is None else backup >= policy["eligible"],
                    healthy_streak=decision.get("healthy_streak"), hold_remaining_s=decision.get("hold_remaining_s"))

    def configuration(self):
        desired = self.store.settings()
        f = self.store.latest(self.session) if self.session else None
        observed = None
        if f:
            observed = dict(revision=f["revision"] or "cli", monitor=f["config"], policy=f["policy"])
        return dict(requested=desired, observed=observed, defaults=Settings.defaults(desired["revision"]),
                    applied=bool(self.connected and f and f["revision"] == desired["revision"]))

    def poll(self, session, ack):
        if time.monotonic() - self.last_prune >= 3600:
            self.store.prune()
            self.last_prune = time.monotonic()
        settings = self.store.settings()
        action = self.store.dispatch(session)
        return dict(session=session, ack=ack, settings=settings, action=action)

    async def collect(self):
        while True:
            writer = None
            try:
                await asyncio.to_thread(self.poll, None, -1)
                self.storage_error = False
                reader, writer = await asyncio.open_unix_connection(self.endpoint)
                ack = -1
                while True:
                    request = await asyncio.to_thread(self.poll, self.session, ack)
                    async with asyncio.timeout(3):
                        writer.write(json.dumps(request).encode() + b"\n")
                        await writer.drain()
                        line = await reader.readline()
                    if not line:
                        break
                    reply = json.loads(line)
                    self.session = reply["session"]
                    frame = reply["frame"]
                    if frame:
                        if frame["record"]:
                            samples = frame["record"]["wans"].values()
                            for sample in samples:
                                Sample.model_validate(sample)
                                sample.pop("started_mono", None)
                            # Preserve probe age through IPC delays and replay. Keep UTC in public samples.
                            completed = [w.pop("completed_mono", None) for w in samples]
                            if completed and None not in completed and max(completed) <= time.monotonic():
                                frame["oldest_mono"] = min(completed)
                        await asyncio.to_thread(self.store.ingest, frame)
                        ack = frame["seq"]
                    self.connected = True
                    if not frame:
                        await asyncio.sleep(.25)
            except sqlite3.Error:
                self.storage_error = True
            except (OSError, ValueError, KeyError, TypeError):
                pass
            finally:
                self.connected = False
                self.session = None
                if writer:
                    writer.close()
                    with suppress(OSError):
                        await writer.wait_closed()
            await asyncio.sleep(.5)
