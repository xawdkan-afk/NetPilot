"""Measurement schema and per-round health evaluation. No I/O or route decisions."""
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Config:
    interval: float = 5
    timeout: int = 2
    latency_ms: float = 150
    loss_percent: float = 20

    def __post_init__(self):
        if not math.isfinite(self.interval) or not 0.25 <= self.interval <= 3600:
            raise ValueError("interval must be 0.25..3600 seconds")
        if type(self.timeout) is not int or not 1 <= self.timeout <= 60:
            raise ValueError("timeout must be an integer from 1 to 60 seconds")
        if not math.isfinite(self.latency_ms) or self.latency_ms <= 0:
            raise ValueError("latency-ms must be finite and greater than zero")
        if not 0 < self.loss_percent <= 100:
            raise ValueError("loss-percent must be greater than zero and at most 100")


@dataclass(frozen=True)
class Wan:
    name: str
    interface: str
    source: str
    target: str


@dataclass
class Probe:
    status: str
    reason: str | None = None
    elapsed_ms: float | None = None


@dataclass
class Echo(Probe):
    sent: int | None = None
    received: int | None = None
    mean_rtt_ms: float | None = None
    loss_percent: float | None = None


@dataclass
class DNS(Probe):
    answers: tuple[str, ...] | None = None
    rcode: str | None = None


@dataclass
class HTTP(Probe):
    code: int | None = None
    body: str | None = None


@dataclass
class Measurement:
    route: Probe
    icmp: Echo
    dns: DNS
    http: HTTP


def classify(m, config, *, age_seconds=0):
    reasons = [f"{name}.{probe.reason}" for name, probe in vars(m).items() if probe.reason]
    if age_seconds > 2 * config.interval:
        return "unknown", [*reasons, "sample.stale"]
    if m.route.status == "unreachable":
        return "down", reasons
    probes = (m.icmp, m.dns, m.http)
    if m.route.status != "ok" or any(p.status in ("error", "missing") for p in probes):
        return "unknown", reasons
    if all(p.status in ("timeout", "unreachable") for p in probes):
        return "down", reasons
    if m.icmp.loss_percent is not None and m.icmp.loss_percent >= config.loss_percent:
        reasons.append("icmp.loss_threshold")
    if m.icmp.mean_rtt_ms is not None and m.icmp.mean_rtt_ms >= config.latency_ms:
        reasons.append("icmp.latency_threshold")
    if reasons or any(p.status != "ok" for p in probes):
        return "degraded", reasons
    return "healthy", []
