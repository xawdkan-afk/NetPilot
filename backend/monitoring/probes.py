"""Read-only, source-bound IPv4 probes in the router network namespace."""
import asyncio
import json
import re
from time import monotonic

from .health import DNS, HTTP, Echo, Measurement, Probe


async def execute(argv):
    """The caller owns the deadline. Cancellation always terminates and reaps the child."""
    p = await asyncio.create_subprocess_exec(
        *argv, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, env={"LC_ALL": "C", "PATH": "/usr/bin:/usr/sbin", "HOME": "/"},
    )
    try:
        stdout, stderr = await p.communicate()
    finally:
        if p.returncode is None:
            try:
                p.kill()
            except ProcessLookupError:
                pass
            await p.wait()
    return p.returncode, stdout.decode(errors="replace"), stderr.decode(errors="replace")


def network_error(text):
    lower = text.lower()
    if any(msg in lower for msg in ("network is unreachable", "no route to host", "host unreachable",
                                    "destination net unreachable", "destination network unreachable")):
        return "unreachable"
    if "timed out" in lower or "timeout" in lower:
        return "timeout"
    if "connection refused" in lower:
        return "refused"
    return None


def parse_ping(rc, out, err):
    counts = re.search(r"^(\d+) packets transmitted, (\d+) received\b", out, re.M)
    if rc not in (0, 1) or not counts:
        if network_error(err) == "unreachable":
            return Echo("unreachable", "network_unreachable")
        return Echo("error", "execution_error" if rc else "invalid_summary")
    sent, received = map(int, counts.groups())
    if sent != 5 or not 0 <= received <= sent:
        return Echo("error", "invalid_counts")
    loss = 100 * (sent - received) / sent
    if not received:
        unreachable = network_error(out) == "unreachable"
        return Echo("unreachable" if unreachable else "timeout", "network_unreachable" if unreachable
                    else "no_replies", sent=sent, received=0, loss_percent=loss)
    rtt = re.search(r"min/avg/max/(?:mdev|stddev) = [\d.]+/(\d+(?:\.\d+)?)/", out)
    if not rtt:
        return Echo("error", "invalid_rtt", sent=sent, received=received, loss_percent=loss)
    return Echo("ok", sent=sent, received=received, mean_rtt_ms=float(rtt[1]), loss_percent=loss)


def parse_dns(rc, out, err, fqdn, expected):
    if rc:
        cause = network_error(out + err)
        if rc == 9 and cause:
            return DNS("failed" if cause == "refused" else cause, cause)
        return DNS("error", "execution_error")
    header = re.search(r"\bstatus: (\w+),", out)
    if not header:
        return DNS("error", "invalid_output")
    rcode = header[1]
    answers = tuple(parts[4] for line in out.splitlines() if len(parts := line.split()) == 5
                    and parts[0].lower() == fqdn and parts[2:4] == ["IN", "A"])
    if rcode != "NOERROR":
        return DNS("failed", rcode.lower(), answers=answers, rcode=rcode)
    if answers != (expected,):
        return DNS("failed", "unexpected_answer", answers=answers, rcode=rcode)
    return DNS("ok", answers=answers, rcode=rcode)


def parse_http(rc, out, err, wan):
    if rc == 28:
        return HTTP("timeout", "timeout")
    if rc == 7:
        if network_error(err) == "unreachable":
            return HTTP("unreachable", "network_unreachable")
        return HTTP("failed", "connect_failed")
    if rc in (8, 18, 52, 55, 56, 63):
        return HTTP("failed", "invalid_response")
    if rc:
        return HTTP("error", "execution_error")
    body, sep, code = out.rpartition("\n")
    if not sep or not re.fullmatch(r"[1-5][0-9]{2}", code):
        return HTTP("error", "invalid_output")
    reason = "unexpected_status" if code != "200" else "unexpected_body" if body != wan + "\n" else None
    return HTTP("failed" if reason else "ok", reason, code=int(code), body=body.strip()[:64])


def parse_route(rc, out, err, wan):
    if rc:
        if network_error(err) == "unreachable":
            return Probe("unreachable", "kernel_unreachable")
        return Probe("error", "lookup_failed")
    data = json.loads(out)
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        return Probe("error", "invalid_lookup")
    route = data[0]
    if (route.get("dev"), route.get("dst"), route.get("from")) != (wan.interface, wan.target, wan.source):
        return Probe("error", "path_mismatch")
    if route.get("gateway") or route.get("type", "unicast") != "unicast":
        return Probe("error", "indirect_path")
    return Probe("ok")


async def bounded(argv, parse, kind, deadline):
    start = monotonic()
    try:
        async with asyncio.timeout_at(deadline):
            result = parse(*await execute(argv))
    except TimeoutError:
        # The local process failed to return a protocol result before the common deadline.
        result = kind("missing", "round_deadline")
    except OSError as exc:
        result = kind("error", f"launch_failed_{exc.errno}")
    except (ValueError, TypeError):
        result = kind("error", "invalid_output")
    result.elapsed_ms = round((monotonic() - start) * 1000, 3)
    return result


async def measure(wan, config, lab, deadline):
    route = await bounded(["/usr/sbin/ip", "-j", "-4", "route", "get", wan.target, "from", wan.source],
                          lambda *r: parse_route(*r, wan), Probe, deadline)
    if route.status != "ok":
        return Measurement(route, Echo("missing", "path_unverified"), DNS("missing", "path_unverified"),
                           HTTP("missing", "path_unverified"))
    timeout = str(config.timeout)
    async with asyncio.TaskGroup() as group:
        ping = group.create_task(bounded(
            [lab["ping"], "-4", "-n", "-I", wan.source, "-c", "5", "-i", "0.25", "-W", timeout, wan.target],
            parse_ping, Echo, deadline))
        dns = group.create_task(bounded(
            ["/usr/bin/dig", "-4", "-r", "-b", wan.source, "@" + wan.target, "-p", "1053",
             lab["fqdn"], "A", "+tries=1", "+time=" + timeout, "+noall", "+comments", "+answer"],
            lambda *r: parse_dns(*r, lab["fqdn"], lab["vip"]), DNS, deadline))
        http = group.create_task(bounded(
            ["/usr/bin/curl", "-q", "-4", "--noproxy", "*", "--interface", wan.source, "--max-time", timeout,
             "--max-filesize", "1024", "--silent", "--show-error", "--write-out", "\n%{http_code}",
             f"http://{wan.target}:8080/health.txt"], lambda *r: parse_http(*r, wan.name), HTTP, deadline))
    return Measurement(route, ping.result(), dns.result(), http.result())
