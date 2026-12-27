"""Optional single-operator connection. Control never waits on the database or API."""
import asyncio
from collections import deque
from dataclasses import asdict
import json
import math
import socket
import time
from uuid import UUID, uuid4

from monitoring.cli import stream
from monitoring.health import Config
from .policy import Policy


class Bridge:
    def __init__(self, controller, lab):
        self.controller = controller
        self.lab = lab
        self.session = uuid4().hex
        self.frames = deque(maxlen=128)
        self.revision = None
        self.pending = None
        self.action = None
        self.owner = None
        self.output = controller.emit
        self.record = None
        self.executing = None
        self.simulation = None
        self.config_changed = False
        self.previous_good = controller.decisions.good.copy()
        self.previous_bad = controller.decisions.bad.copy()

    def publish(self, event):
        # Preserve the controller's decision separately from post-action counters in the trace.
        trace = dict(event, session=self.session, config_revision=self.revision)
        if self.record:
            d = self.controller.decisions
            samples = self.record.get("wans", {})
            resets = ["configuration_changed"] if self.config_changed else []
            if "reset_reason" in event:
                resets.append(event["reset_reason"])
            if event.get("reason") in ("invalid_measurement", "route_resynchronized", "route_unavailable"):
                resets.append(event["reason"])
            elif event["outcome"] in ("verified", "reconciled", "failed", "conflict"):
                resets.append("route_" + event["outcome"])
            elif not resets and "healthy_streak" in event:
                for name, state in event.get("states", {}).items():
                    if self.previous_good[name] and not d.good[name]:
                        resets.append(f"{name}.healthy_ended.{state}")
                    if self.previous_bad[name] and not d.bad[name]:
                        resets.append(f"{name}.unhealthy_ended.{state}")
            self.previous_good = d.good.copy()
            self.previous_bad = d.bad.copy()
            trace.update(measured={k: w.get("state") for k, w in samples.items()},
                         probe_reasons={k: w["reasons"] for k, w in samples.items() if w.get("reasons")},
                         fresh_for_s=event.get("fresh_for_s"),
                         started_at=self.record.get("started_at"), completed_at=self.record.get("completed_at"),
                         completed_mono=self.record.get("completed_mono"), duration_ms=self.record.get("duration_ms"),
                         reset_reasons=resets, good_after=self.previous_good, bad_after=self.previous_bad)
        self.output(trace)
        self.frames.append(dict(session=self.session, seq=event.get("round", 0), event=event,
                                simulation=self.simulation, failback_block=self.failback_block(event),
                                record=self.record, revision=self.revision, action=self.executing,
                                config=asdict(self.controller.config), policy=asdict(self.controller.decisions.policy)))

    def before_round(self):
        self.config_changed = False
        if self.pending:
            rev, config, policy = self.pending
            self.pending = None
            ctrl = self.controller
            d = ctrl.decisions
            if (ctrl.config, d.policy) != (config, policy):
                self.config_changed = True
                ctrl.config = config
                d.policy = policy
                d.clear()
                d.until = max(d.until, ctrl.clock() + policy.hold_down)
            self.revision = rev
        return self.controller.config

    def failback_block(self, event):
        # Advisory only. Decisions.evaluate always rechecks a request on its processing round.
        d = self.controller.decisions
        if event.get("new_route") != "backup":
            return "Backup must be active"
        if event.get("outcome") != "held" or "healthy_streak" not in event:
            return "Awaiting controller evaluation"
        if "unknown" in event.get("states", {}).values():
            return "Unknown WAN health"
        if d.good["primary"] < d.policy.recovery:
            return "Primary recovery in progress"
        if event["hold_remaining_s"] > 0:
            return "Hold-down in progress"
        if d.attempts >= 2:
            return "Route attempts exhausted"
        return None

    async def observe_simulation(self, action):
        fields = {}
        if action:
            profile = action["profile"]
            remaining = action["expires"] - time.time()
            if remaining <= 0:
                action["expired"] = True
            else:
                fields = dict(profile=profile, deadline=time.monotonic()+min(6, remaining))
        reply = await self.controller.rpc("simulation", **fields)
        self.simulation = reply.get("simulation")
        if action:
            action["simulation_result"] = reply

    async def round(self, record):
        self.record = record
        action, self.action = self.action, None
        self.executing = action
        if action and action["expires"] <= time.time():
            action["expired"] = True
        manual = bool(action and not action.get("expired") and action["kind"] == "request-failback")
        if not self.lab.get("simulation"):
            await self.controller.round(record, request=manual)
        else:
            # Serialize the two RPCs. Never mutate the lab before evaluating this round.
            events = []
            self.controller.emit = events.append
            self.simulation = None
            try:
                await self.controller.round(record, request=manual)
                change = action if action and action["kind"] == "simulate" else None
                await self.observe_simulation(change)
            finally:
                self.controller.emit = self.publish
                for event in events:
                    self.publish(event)
        self.executing = None

    def exchange(self, msg):
        if msg.get("session") == self.session:
            ack = msg.get("ack", -1)
            while self.frames and self.frames[0]["seq"] <= ack:
                self.frames.popleft()
            desired = msg.get("settings")
            if desired and desired["revision"] != self.revision:
                config = Config(**desired["monitor"])
                policy = Policy(**desired["policy"])
                if type(policy.auto_failback) is not bool or type(policy.degraded_unhealthy) is not bool:
                    raise ValueError("invalid policy flags")
                self.pending = (desired["revision"], config, policy)
            action = msg.get("action")
            if action and not self.action:
                if (type(action) is not dict or set(action) - {"kind", "id", "profile", "expires"} or
                        str(UUID(action["id"])) != action["id"] or
                        type(action["expires"]) not in (float, int) or not math.isfinite(action["expires"])):
                    raise ValueError("Invalid action envelope")
                if action["kind"] == "simulate":
                    p = action["profile"]
                    if (not self.lab.get("simulation") or type(p) is not dict or
                            set(p) != {"wan", "delay_ms", "loss_percent", "revision"} or
                            p["wan"] not in ("primary", "backup", "all") or
                            any(type(p[k]) is not int or p[k] < 0 for k in ("delay_ms", "loss_percent", "revision")) or
                            p["delay_ms"] > 2000 or p["loss_percent"] > 100 or
                            (p["wan"] == "all" and (p["delay_ms"] or p["loss_percent"]))):
                        raise ValueError("Invalid simulation")
                elif action["kind"] not in ("request-failback", "verify-route") or action.get("profile") is not None:
                    raise ValueError("Invalid action")
                self.action = action
        return {"session": self.session, "frame": self.frames[0] if self.frames else None}

    async def handle(self, reader, writer):
        try:
            if self.owner:
                return
            self.owner = writer
            while True:
                async with asyncio.timeout(5):
                    line = await reader.readline()
                    if not line:
                        return
                    result = self.exchange(json.loads(line))
                    writer.write(json.dumps(result, allow_nan=False).encode() + b"\n")
                    await writer.drain()
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            pass
        finally:
            if self.owner is writer:
                self.owner = None
            writer.close()

    async def run(self, rounds):
        ctrl = self.controller
        ctrl.emit = self.publish
        sock = socket.socket(fileno=self.lab["api_fd"])
        async with await asyncio.start_unix_server(self.handle, sock=sock) as server:
            try:
                await ctrl.start()
                await stream(ctrl.config, rounds, self.lab, self.round, before_round=self.before_round)
            finally:
                if self.owner:
                    self.owner.close()
