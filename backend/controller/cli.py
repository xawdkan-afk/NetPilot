"""Unprivileged routing controller. Only the inherited actuator socket can select a route."""
import argparse
import asyncio
from dataclasses import asdict
import json
import os
import signal
import socket
import sys
import time

from monitoring.cli import stream, utc, verified_context
from monitoring.health import Config
from .policy import Decisions, Policy, WANS, validate


class Channel:
    def __init__(self, sock):
        self.sock = sock
        sock.setblocking(False)

    async def __call__(self, op, **fields):
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(8):
            await loop.sock_sendall(self.sock, json.dumps(dict(op=op, **fields), allow_nan=False).encode())
            reply = await loop.sock_recv(self.sock, 4096)
        if not reply:
            raise ConnectionError("actuator closed")
        return json.loads(reply)


class Controller:
    def __init__(self, config, policy, paths, rpc, emit, clock=time.monotonic):
        self.config, self.paths, self.rpc, self.emit = config, paths, rpc, emit
        self.clock = clock
        self.decisions = Decisions(policy, clock())
        self.route = self.revision = None
        self.seq = 0
        self.last_end = None

    async def start(self):
        reply = await self.rpc("peek")
        self.route, self.revision = reply["route"], reply["revision"]
        self.emit(dict(event="startup", timestamp=utc(), euid=os.geteuid(), previous_route=None,
                       new_route=self.route, states=dict.fromkeys(WANS, "unknown"), reason="kernel_readback",
                       outcome="observed" if self.route else "unavailable", policy=asdict(self.decisions.policy)))

    async def round(self, record, *, request=False):
        d = self.decisions
        previous = self.route
        states = dict.fromkeys(WANS, "unknown")
        event = dict(event="decision", timestamp=utc(), round=record.get("round"), previous_route=previous,
                     new_route=None, target=None, states=states, outcome="held", connectivity="unverified")
        try:
            snapshot = await self.rpc("read")
            route, revision = snapshot["route"], snapshot["revision"]
            manual = request or snapshot.get("manual", False)
            event.update(new_route=route, operator_request=manual)
            changed = (route, revision) != (previous, self.revision)
            self.route, self.revision = route, revision
            if route not in WANS or changed:
                attempts = d.attempts
                d.restart(self.clock())
                if route is None or previous is None:
                    d.attempts = attempts
                event.update(reason="route_unavailable" if route is None else "route_resynchronized",
                             outcome="unavailable" if route is None else "observed")
                return
            try:
                now = self.clock()
                states, expires = validate(record, self.config, self.paths, now)
                seq, end = record["round"], record["completed_mono"]
                event["fresh_for_s"] = round(expires - now, 6)
                if seq <= self.seq or (self.last_end is not None and end <= self.last_end):
                    raise ValueError("duplicate or reordered round")
                if seq != self.seq + 1:
                    event["reset_reason"] = "sequence_gap"
                    d.clear()
                elif self.last_end is not None and end - self.last_end > self.config.timeout + 2 + 2 * self.config.interval:
                    event["reset_reason"] = "time_gap"
                    d.clear()
                self.seq, self.last_end = seq, end
            except (ValueError, KeyError, TypeError, OverflowError) as exc:
                d.clear()
                event.update(reason="invalid_measurement", detail=str(exc))
                return
            event.update(states=states, measurement_at=record["completed_at"])
            target, reason = d.evaluate(route, states, self.clock(), manual)
            event.update(target=target, reason=reason, healthy_streak=d.good.copy(), unhealthy_streak=d.bad.copy(),
                         hold_remaining_s=max(0, d.until - self.clock()))
            if target is None:
                return
            reply = await self.rpc("select", expected=route, target=target, revision=revision,
                                   deadline=min(self.clock() + 4, expires))
            actual, outcome = reply["route"], reply["outcome"]
            self.route, self.revision = actual, reply["revision"]
            event.update(new_route=actual, outcome=outcome, detail=reply.get("detail"),
                         verified_at=reply.get("verified_at"), verified_mono=reply.get("verified_mono"),
                         lookup=reply.get("lookup"))
            if actual is None:
                event.update(outcome="uncertain", reason="route_unverified")
                raise ConnectionError("Cannot verify the route after an actuator request")
            if actual == target and outcome in ("verified", "reconciled"):
                d.restart(self.clock())
            elif outcome == "conflict":
                d.restart(self.clock())
            else:
                d.failed(self.clock())
        except (OSError, TimeoutError, ValueError, KeyError) as exc:
            # An acknowledgement can be lost after a kernel write. Close this session.
            event.update(new_route=None, reason="actuator_unavailable", outcome="uncertain", detail=str(exc))
            raise
        finally:
            event["timestamp"] = utc()
            self.emit(event)


def output(event):
    print(json.dumps(event, allow_nan=False, separators=(",", ":")), flush=True)


async def run(config, policy, rounds, lab, sock):
    ctrl = Controller(config, policy, lab["paths"], Channel(sock), output)

    async def session():
        if "api_fd" in lab:
            from .bridge import Bridge
            await Bridge(ctrl, lab).run(rounds)
        else:
            await ctrl.start()
            await stream(config, rounds, lab, ctrl.round)

    task = asyncio.create_task(session())
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        pass
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--interval", type=float, default=Config.interval)
    p.add_argument("--timeout", type=int, default=Config.timeout)
    p.add_argument("--latency-ms", type=float, default=Config.latency_ms)
    p.add_argument("--loss-percent", type=float, default=Config.loss_percent)
    p.add_argument("--rounds", type=int)
    p.add_argument("--failures", type=int, default=Policy.failures)
    p.add_argument("--eligible", type=int, default=Policy.eligible)
    p.add_argument("--recovery", type=int, default=Policy.recovery)
    p.add_argument("--hold-down", type=float, default=Policy.hold_down)
    p.add_argument("--no-auto-failback", action="store_true")
    p.add_argument("--retain-degraded", action="store_true")
    a = p.parse_args()
    try:
        if a.rounds is not None and a.rounds < 1:
            raise ValueError("rounds must be positive")
        config = Config(a.interval, a.timeout, a.latency_ms, a.loss_percent)
        policy = Policy(a.failures, a.eligible, a.recovery, a.hold_down, not a.no_auto_failback,
                        not a.retain_degraded)
        lab = verified_context()
        with socket.socket(fileno=lab["actuator_fd"]) as sock:
            asyncio.run(run(config, policy, a.rounds, lab, sock))
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    except (ValueError, OSError, KeyError) as exc:
        p.exit(2, f"netpilot-controller: {exc}\n")
