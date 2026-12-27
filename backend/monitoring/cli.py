"""Continuous NetPilot measurement stream. One JSON object per completed two-path round."""
import argparse
import asyncio
from dataclasses import asdict
from datetime import datetime, timezone
import inspect
import json
import os
from pathlib import Path
import signal
import sys
from time import monotonic

from .health import Config, Wan, classify
from .probes import measure


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


async def observe(wan, config, lab, deadline, old):
    begin = monotonic()
    started = utc()
    measurements = await measure(wan, config, lab, deadline)
    end = monotonic()
    state, reasons = classify(measurements, config)
    sample = {**asdict(wan), "started_at": started, "completed_at": utc(),
              **asdict(measurements), "state": state, "reasons": reasons,
              "transition": {"from": old, "to": state} if state != old else None}
    if "actuator_fd" in lab:
        sample.update(started_mono=begin, completed_mono=end)
    return sample


async def stream(config, limit, lab, emit, *, before_round=None):
    loop = asyncio.get_running_loop()
    paths = [Wan(**fields) for fields in lab["paths"]]
    previous = {wan.name: None for wan in paths}
    tick = loop.time()
    number = 0
    while limit is None or number < limit:
        if before_round is not None:
            config = before_round()
        started = utc()
        begin = monotonic()
        deadline = begin + config.timeout + 2  # echo send train and local process/route overhead
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(observe(wan, config, lab, deadline, previous[wan.name])) for wan in paths]
        results = {task.result()["name"]: task.result() for task in tasks}
        number += 1
        end = monotonic()
        record = {"round": number, "started_at": started, "completed_at": utc(),
                  "duration_ms": round((end - begin) * 1000, 3),
                  "euid": os.geteuid(), "config": asdict(config), "wans": results}
        if "actuator_fd" in lab:
            record.update(started_mono=begin, completed_mono=end)
        emitted = emit(record)
        if inspect.isawaitable(emitted):
            await emitted
        previous = {name: value["state"] for name, value in results.items()}
        if number == limit:
            return
        tick += config.interval
        now = loop.time()
        if tick < now:
            tick += (int((now - tick) / config.interval) + 1) * config.interval
        await asyncio.sleep(max(0, tick - now))


def verified_context():
    lab = json.loads(os.environ.get("NETPILOT_MONITOR", "{}"))
    ns = Path("/proc/self/ns/net").stat()
    fields = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines()
                  if ":" in line)
    if (not lab or os.geteuid() != 65534 or os.getegid() != 65534
            or int(fields["CapBnd"].strip(), 16) or int(fields["CapEff"].strip(), 16)
            or int(fields["NoNewPrivs"]) != 1 or lab["namespace"] != [ns.st_dev, ns.st_ino]):
        raise ValueError("launch via the installed netpilot-lab monitor command inside np-router")
    return lab


async def run(config, limit, lab):
    def emit(record):
        print(json.dumps(record, separators=(",", ":"), allow_nan=False), flush=True)

    task = asyncio.create_task(stream(config, limit, lab, emit))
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
    p.add_argument("--rounds", type=int, help="stop after this many rounds (default: continuous)")
    args = p.parse_args()
    try:
        if args.rounds is not None and args.rounds < 1:
            raise ValueError("rounds must be positive")
        config = Config(args.interval, args.timeout, args.latency_ms, args.loss_percent)
        asyncio.run(run(config, args.rounds, verified_context()))
    except (ValueError, OSError) as exc:
        if isinstance(exc, BrokenPipeError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            return
        p.exit(2, f"netpilot-monitor: {exc}\n")
