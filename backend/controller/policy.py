"""Phase 3 policy. Time, observations and actual route are supplied by the caller."""
from dataclasses import asdict, dataclass
from datetime import datetime
import math

from monitoring.health import DNS, HTTP, Echo, Measurement, Probe, classify

WANS = ("primary", "backup")


@dataclass(frozen=True)
class Policy:
    failures: int = 3
    eligible: int = 3
    recovery: int = 6
    hold_down: float = 30
    auto_failback: bool = True
    degraded_unhealthy: bool = True

    def __post_init__(self):
        for n in (self.failures, self.eligible, self.recovery):
            if type(n) is not int or not 1 <= n <= 10000:
                raise ValueError("consecutive thresholds must be integers in 1..10000")
        if not math.isfinite(self.hold_down) or not 0 <= self.hold_down <= 86400:
            raise ValueError("hold-down must be 0..86400 seconds")


def stamp(s):
    d = datetime.fromisoformat(s)
    if d.utcoffset() is None:
        raise ValueError("timestamp must have a UTC offset")
    return d.timestamp()


def bounds(sample):
    # UTC labels are for history. The local worker's monotonic clock orders evidence.
    stamp(sample["started_at"])
    stamp(sample["completed_at"])
    start, end = sample.get("started_mono"), sample.get("completed_mono")
    if not all(type(t) in (int, float) and math.isfinite(t) and t >= 0 for t in (start, end)):
        raise ValueError("missing or invalid monotonic timestamp")
    return start, end


def validate(record, config, paths, now):
    """Return states and monotonic expiry of the oldest path, or reject the entire round."""
    if type(record["round"]) is not int or record["round"] < 1 or set(record["wans"]) != set(WANS):
        raise ValueError("invalid round identity")
    if record["config"] != asdict(config) or record["euid"] != 65534:
        raise ValueError("unexpected monitor configuration or identity")
    start, end = bounds(record)
    if not start <= end <= now or end - start > config.timeout + 2.5:
        raise ValueError("invalid round timestamps")
    expiry = end + 2 * config.interval
    states = {}
    for path in paths:
        name = path["name"]
        w = record["wans"][name]
        if any(w[k] != v for k, v in path.items()):
            raise ValueError("incorrect WAN identity")
        started, completed = bounds(w)
        if not start <= started <= completed <= end:
            raise ValueError("misordered WAN timestamps")
        expiry = min(expiry, completed + 2 * config.interval)
        m = Measurement(Probe(**w["route"]), Echo(**w["icmp"]), DNS(**w["dns"]), HTTP(**w["http"]))
        for check in vars(m).values():
            if check.status not in ("ok", "failed", "unreachable", "timeout", "missing", "error"):
                raise ValueError("invalid probe status")
        if m.route.status != "ok" and any(p.status != "missing" for p in (m.icmp, m.dns, m.http)):
            raise ValueError("protocol evidence on an unverified route")
        if m.route.status == "unreachable" and m.route.reason != "kernel_unreachable":
            raise ValueError("unconfirmed route unreachability")
        e = m.icmp
        if e.sent is not None or e.received is not None or e.loss_percent is not None:
            if (type(e.sent) is not int or e.sent != 5 or type(e.received) is not int
                    or not 0 <= e.received <= e.sent or e.loss_percent != 100 * (e.sent - e.received) / e.sent):
                raise ValueError("invalid echo counts")
        if e.status == "timeout" and (e.sent != 5 or e.received != 0):
            raise ValueError("timeout without completed echo evidence")
        if e.status == "ok" and (not e.received or e.mean_rtt_ms is None):
            raise ValueError("missing echo evidence")
        if e.mean_rtt_ms is not None and (not e.received or not math.isfinite(e.mean_rtt_ms) or e.mean_rtt_ms < 0):
            raise ValueError("invalid RTT")
        if m.dns.status == "ok" and (m.dns.rcode != "NOERROR" or list(m.dns.answers) != ["192.0.2.80"]):
            raise ValueError("invalid DNS evidence")
        if m.http.status == "ok" and (m.http.code != 200 or m.http.body != name):
            raise ValueError("invalid HTTP evidence")
        state, _ = classify(m, config)
        if state != w["state"]:
            raise ValueError("state disagrees with measurements")
        states[name] = state
    if set(states) != set(WANS) or now >= expiry:
        raise ValueError("missing or stale WAN observation")
    return states, expiry


class Decisions:
    def __init__(self, policy, now):
        self.policy = policy
        self.restart(now)

    def clear(self):
        self.good = dict.fromkeys(WANS, 0)
        self.bad = dict.fromkeys(WANS, 0)

    def restart(self, now):
        self.clear()
        self.until = now + self.policy.hold_down
        self.attempts = 0

    def failed(self, now):
        self.clear()
        self.attempts += 1
        self.until = now + self.policy.hold_down

    def evaluate(self, active, states, now, manual=False):
        p = self.policy
        for name in WANS:
            state = states[name]
            unhealthy = state == "down" or (state == "degraded" and p.degraded_unhealthy)
            self.good[name] = self.good[name] + 1 if state == "healthy" else 0
            self.bad[name] = self.bad[name] + 1 if unhealthy else 0
        other = "backup" if active == "primary" else "primary"
        if states[active] == "healthy" and (active == "primary" or states["primary"] != "healthy"):
            self.attempts = 0
        if "unknown" in states.values():
            return None, "unknown_health"
        if "healthy" not in states.values():
            return None, "neither_path_healthy"
        emergency = self.bad[active] >= p.failures and self.good[other] >= p.eligible
        returning = (active == "backup" and self.good["primary"] >= p.recovery
                     and (p.auto_failback or manual))
        if not (emergency or returning):
            return None, "request_ineligible" if manual else "retain_route"
        if now < self.until:
            return None, "hold_down"
        if self.attempts >= 2:
            return None, "action_attempts_exhausted"
        reason = "active_unhealthy" if emergency else "requested_failback" if manual else "primary_recovered"
        return other, reason
