#!/usr/bin/env python3
"""Optional Linux proxy listener accounting and Clash subscription server."""
import argparse
import datetime as dt
import fcntl
import hmac
import http.server
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
from urllib.parse import unquote_to_bytes
from uuid import uuid4


BEIJING = dt.timezone(dt.timedelta(hours=8))
MONTH = r"[0-9]{4}(?:0[1-9]|1[0-2])"
DIRECTIONS = ("upload", "download")
TABLES = {"sbyg": "proxy_monthly_sbyg", "argosbx": "proxy_monthly_argosbx"}
LEGACY_PREFIX = {"sbyg": "PM_SBYG", "argosbx": "PM_AGSBX"}
FAMILIES = {"both": (4, 6), "ipv4": (4,), "ipv6": (6,)}
HOOKS = {"INPUT": ("I", "upload", "--dport"), "OUTPUT": ("O", "download", "--sport")}
LEGACY_ID = re.compile(r"pm_(m(" + MONTH + r")_(upload|download)_([46])_(tcp|udp)_([0-9]+))_[a-f0-9]{16}")
COUNTER_NAME = re.compile(r"m(" + MONTH + r")_(upload|download)(?:_[46]_(?:tcp|udp)_[0-9]+_[a-f0-9]{16})?")
SUBSCRIPTIONS = {
    b"clmi.yaml": "application/yaml",
    b"sbox.json": "application/json",
    b"jhsub.txt": "text/plain; charset=utf-8",
}


def calendar(now):
    local = now.astimezone(BEIJING)
    start = local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    next_month = (start + dt.timedelta(days=32)).replace(day=1)
    return start, next_month


def utc_literal(value):
    return '"' + value.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S") + '"'


def make_rules(table, snapshot, now, tcp, udp):
    prefix = f"inet {table}"
    if snapshot is None:
        lines = [f"add table {prefix}",
                 f"add chain {prefix} ingress {{ type filter hook input priority 10; policy accept; }}",
                 f"add chain {prefix} egress {{ type filter hook output priority 10; policy accept; }}"]
    else:
        lines = [f"flush chain {prefix} ingress", f"flush chain {prefix} egress"]
    counters = snapshot[1] if snapshot is not None else {}
    for start in calendar(now):
        end = (start + dt.timedelta(days=32)).replace(day=1)
        month = start.strftime("%Y%m")
        when = f"meta time >= {utc_literal(start)} meta time < {utc_literal(end)}"
        for direction, chain, field in (("upload", "ingress", "dport"),
                                        ("download", "egress", "sport")):
            counter = f"m{month}_{direction}"
            if counter not in counters:
                lines.append(f"add counter {prefix} {counter}")
            for proto, ports in (("tcp", tcp), ("udp", udp)):
                if ports:
                    port_set = "{ " + ", ".join(map(str, sorted(ports))) + " }"
                    lines.append(f"add rule {prefix} {chain} {proto} {field} {port_set} "
                                 f"{when} counter name {counter}")
    return "\n".join(lines) + "\n"


def netfilter(*args, text=None):
    # nft parses date strings in its process timezone. xt_time interprets UTC by default.
    return subprocess.run(args, input=text, universal_newlines=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env={**os.environ, "TZ": "UTC", "LC_ALL": "C"}, timeout=5)


def nft(*args, text=None):
    return netfilter("nft", *args, text=text)


def require(result):
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "netfilter command failed")
    return result.stdout


def snapshot(table):
    result = nft("-j", "-a", "list", "table", "inet", table)
    if result.returncode:
        listing = json.loads(require(nft("-j", "list", "tables")))["nftables"]
        if not any((row.get("table", {}).get("family"), row.get("table", {}).get("name"))
                   == ("inet", table) for row in listing):
            return None
    rows = json.loads(require(result))["nftables"]
    handle = next(row["table"]["handle"] for row in rows if "table" in row)
    counters = {row["counter"]["name"]: row["counter"]["bytes"]
                for row in rows if "counter" in row}
    return handle, counters


def legacy_time(value):
    return value.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def legacy_desired(instance, family, now, tcp, udp):
    result = {}
    for start in calendar(now):
        # xt_time's stop is inclusive, unlike the nftables expression.
        end = (start + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(seconds=1)
        when = ("-m", "time", "--datestart", legacy_time(start), "--datestop", legacy_time(end))
        for suffix, direction, port_match in HOOKS.values():
            chain = LEGACY_PREFIX[instance] + "_" + suffix
            for transport, listeners in (("tcp", tcp), ("udp", udp)):
                for number in sorted(listeners):
                    key = f"m{start:%Y%m}_{direction}_{family}_{transport}_{number}"
                    result[key] = (chain, "-p", transport, "-m", transport, port_match, str(number), *when)
    return result


def legacy_rules(instance, family, listing):
    chains = {LEGACY_PREFIX[instance] + "_" + value[0]: hook for hook, value in HOOKS.items()}
    found, hooks, rules = set(), set(), {}
    for line in listing.splitlines():
        if line.startswith(":"):
            name = line[1:].split()[0]
            if name in chains:
                found.add(name)
            continue
        item = re.fullmatch(r"\[(\d+):(\d+)\]\s+(-A .+)", line)
        if item is None:
            continue
        append, chain, *tail = shlex.split(item[3])
        if len(tail) == 2 and tail[0] == "-j" and chains.get(tail[1]) == chain:
            if chain in hooks:
                raise ValueError(f"duplicate {chain} accounting hook")
            hooks.add(chain)
        if chain not in chains:
            continue
        tag = LEGACY_ID.fullmatch(tail[-1]) if tail[-3:-1] == ["comment", "--comment"] else None
        if tag is None or len(tail) < 4 or tail[-4] != "-m" or tag[4] != str(family):
            raise ValueError(f"unexpected rule in dedicated chain {chain}")
        hook = chains[chain]
        if HOOKS[hook][1] != tag[3] or tag[1] in rules or tail[:6] != ["-p", tag[5], "-m", tag[5], HOOKS[hook][2], tag[6]]:
            raise ValueError(f"unexpected match in dedicated chain {chain}")
        rules[tag[1]] = ((chain, *tail), tail[-1][3:], int(item[2]))
    return found, hooks, rules


class Legacy:
    def __init__(self, instance, families):
        self.instance = instance
        self.families = families

    def run(self, family, *args):
        return require(netfilter("iptables" if family == 4 else "ip6tables", "-w", "-t", "mangle", *args))

    def read(self):
        return {family: legacy_rules(self.instance, family, require(netfilter(
            "iptables-save" if family == 4 else "ip6tables-save", "-c", "-t", "mangle"))) for family in self.families}

    @staticmethod
    def counters(live):
        return {key: count for _, _, rules in live.values() for _, key, count in rules.values()}

    def sync(self, live, now, tcp, udp):
        # Install both families' rules before attaching either hook on an initial install.
        for family, (chains, hooks, rules) in live.items():
            desired = legacy_desired(self.instance, family, now, tcp, udp)
            for suffix, _, _ in HOOKS.values():
                name = LEGACY_PREFIX[self.instance] + "_" + suffix
                if name not in chains:
                    self.run(family, "-N", name)
            for key, match in desired.items():
                if key not in rules:
                    self.run(family, "-A", *match, "-m", "comment", "--comment", f"pm_{key}_{uuid4().hex[:16]}")
            for key, (rule, _, _) in rules.items():
                if key not in desired:
                    self.run(family, "-D", *rule)
        for family, (_, hooks, _) in live.items():
            for hook, (suffix, _, _) in HOOKS.items():
                if hook not in hooks:
                    self.run(family, "-I", hook, "1", "-j", LEGACY_PREFIX[self.instance] + "_" + suffix)
        return self.read()

    def dirty(self, live, now, tcp, udp):
        return any(len(chains) != len(HOOKS) or len(hooks) != len(HOOKS) or
                   rules.keys() != legacy_desired(self.instance, family, now, tcp, udp).keys()
                   for family, (chains, hooks, rules) in live.items())

    def detach(self):
        for family, (chains, hooks, rules) in self.read().items():
            for hook in hooks:
                self.run(family, "-D", hook, "-j", LEGACY_PREFIX[self.instance] + "_" + HOOKS[hook][0])
            for rule, _, _ in rules.values():
                self.run(family, "-D", *rule)
            for chain in chains:
                self.run(family, "-X", chain)


def backend_for(requested, state, now, tcp, udp):
    if state is not None:
        pinned = state.get("backend", "nft")
        if requested and requested != "auto" and requested != pinned:
            raise ValueError("statistics backend differs from the saved state; refusing to count twice")
        if pinned not in ("nft", "iptables"):
            raise ValueError("unknown saved statistics backend")
        return pinned
    if requested and requested != "auto":
        return requested
    if shutil.which("nft"):
        probe = make_rules("proxy_monthly_probe_" + uuid4().hex[:8], None, now, tcp, udp)
        result = nft("-c", "-f", "-", text=probe)
        if result.returncode == 0:
            return "nft"
        print("nftables compatibility probe failed; trying iptables", file=sys.stderr, flush=True)
    return "iptables"


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def persist(path, state):
    fd, temp = tempfile.mkstemp(prefix=".usage-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            json.dump(state, output, separators=(",", ":"))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temp, path)
        directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        # mkstemp allocated this exact path; on success it has already been renamed.
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def merge(state, source, generation, counters):
    if state is None:
        state = {"source": source, "months": {}}
    elif state["source"] != source:
        raise ValueError("state belongs to a different deployment")
    same = state.get("generation") == generation
    previous = state.get("previous", {}) if same else {}
    observed = {}
    for name, value in counters.items():
        match = COUNTER_NAME.fullmatch(name)
        if not match:
            continue
        month, direction = match.groups()
        row = state["months"].setdefault(month, dict.fromkeys(DIRECTIONS, 0))
        old = previous.get(name, 0)
        row[direction] += value - old if value >= old else value
        observed[name] = value
    state.update(generation=generation, previous=observed)
    return state


def interface_counters(name):
    # One interface, or a comma-separated list summed together (e.g. IPv4 + IPv6 NICs).
    received = sent = 0
    for item in name.split(","):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", item):
            raise ValueError("invalid network interface")
        base = Path("/sys/class/net") / item / "statistics"
        received += int((base / "rx_bytes").read_text(encoding="ascii"))
        sent += int((base / "tx_bytes").read_text(encoding="ascii"))
    return received, sent


def _add_interface_delta(state, start, end, received, sent):
    """Add an RX/TX delta, splitting it proportionally at Beijing month boundaries."""
    if end <= start:
        row = state["months"].setdefault(dt.datetime.fromtimestamp(end, BEIJING).strftime("%Y%m"),
                                         dict.fromkeys(DIRECTIONS, 0))
        row["download"] += received
        row["upload"] += sent
        return
    cursor, done_rx, done_tx = start, 0, 0
    while cursor < end:
        local = dt.datetime.fromtimestamp(cursor, BEIJING)
        boundary = calendar(local)[1].timestamp()
        segment_end = min(end, boundary)
        target_rx = round(received * (segment_end - start) / (end - start))
        target_tx = round(sent * (segment_end - start) / (end - start))
        row = state["months"].setdefault(local.strftime("%Y%m"), dict.fromkeys(DIRECTIONS, 0))
        # Server-interface mapping: RX is download and TX is upload.
        row["download"] += target_rx - done_rx
        row["upload"] += target_tx - done_tx
        cursor, done_rx, done_tx = segment_end, target_rx, target_tx


def merge_interface(state, source, interface, boot_id, counters, now):
    month = now.astimezone(BEIJING).strftime("%Y%m")
    stamp = now.timestamp()
    if state is None:
        # The first sample is only a baseline: traffic before deployment is not invented.
        return {"source": source, "backend": "interface", "interface": interface,
                "months": {month: dict.fromkeys(DIRECTIONS, 0)}, "boot_id": boot_id,
                "previous_interface": list(counters), "last_sample": stamp}
    if (state.get("source") != source or state.get("backend") != "interface"
            or state.get("interface") != interface):
        raise ValueError("state belongs to a different deployment or statistics backend")
    previous = state.get("previous_interface")
    if (not isinstance(previous, list) or len(previous) != 2
            or any(type(value) is not int or value < 0 for value in previous)):
        raise ValueError("invalid saved interface counters")
    if state.get("boot_id") != boot_id:
        deltas = counters  # Counters restarted at boot; their current values are the new delta.
    else:
        deltas = tuple(current - old if current >= old else current
                       for current, old in zip(counters, previous))
    _add_interface_delta(state, float(state.get("last_sample", stamp)), stamp, *deltas)
    state["months"].setdefault(month, dict.fromkeys(DIRECTIONS, 0))
    state.update(boot_id=boot_id, previous_interface=list(counters), last_sample=stamp)
    return state


def track(args):
    if not getattr(args, "interface", "") and not (args.tcp or args.udp):
        raise ValueError("configure at least one TCP or UDP proxy listener")
    table = TABLES[args.instance]
    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    args.state.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    with args.state.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state = load(args.state)
        if state is not None and state.get("source") != table:
            raise ValueError("state belongs to a different deployment")
        if getattr(args, "interface", ""):
            print(f"monthly accounting backend: interface {args.interface}", flush=True)
            first = True
            while True:
                try:
                    now = dt.datetime.now(BEIJING)
                    state = merge_interface(state, table, args.interface, boot_id,
                                            interface_counters(args.interface), now)
                    persist(args.state, state)
                    first = False
                except (OSError, RuntimeError, ValueError) as exc:
                    if first or stop.is_set():
                        raise
                    print(f"collection failed, will retry: {exc}", file=sys.stderr, flush=True)
                    now = dt.datetime.now(BEIJING)
                if stop.is_set():
                    break
                boundary = calendar(now)[1]
                stop.wait(max(0.1, min(30.0, (boundary - now).total_seconds())))
            return
        backend = backend_for(args.backend, state, dt.datetime.now(BEIJING), args.tcp, args.udp)
        if backend == "nft" and args.family not in ("", "both"):
            raise ValueError("an explicit IP family requires the iptables backend")
        families = FAMILIES[args.family or "both"]
        if backend == "iptables" and state is not None and state.get("families") not in (None, list(families)):
            raise ValueError("IP families differ from saved state; detach old rules before reconfiguration")
        legacy = Legacy(args.instance, families) if backend == "iptables" else None
        print(f"monthly accounting backend: {backend}", flush=True)

        def save(generation, counters):
            nonlocal state
            state = merge(state, table, generation, counters)
            state["backend"] = backend
            if legacy is not None:
                state["families"] = list(families)
            persist(args.state, state)

        configured = None
        first = True
        while True:
            try:
                now = dt.datetime.now(BEIJING)
                month = now.strftime("%Y%m")
                if legacy is None:
                    live = snapshot(table)
                    if live is None or configured != (live[0], month):
                        require(nft("-f", "-", text=make_rules(table, live, now, args.tcp, args.udp)))
                        live = snapshot(table)
                        if live is None:
                            raise RuntimeError("accounting table disappeared")
                        configured = (live[0], month)
                    save(f"{boot_id}:{live[0]}", live[1])
                else:
                    live = legacy.read()
                    generation = f"{boot_id}:iptables"
                    if legacy.dirty(live, now, args.tcp, args.udp):
                        # Account the previous rules before removing an expired month or old port.
                        save(generation, legacy.counters(live))
                        live = legacy.sync(live, now, args.tcp, args.udp)
                    save(generation, legacy.counters(live))
                first = False
            except (OSError, RuntimeError, subprocess.SubprocessError, ValueError) as exc:
                if first or stop.is_set():
                    raise
                print(f"collection failed, will retry: {exc}", file=sys.stderr, flush=True)
            if stop.is_set():
                break
            stop.wait(30)


def userinfo(path, instance, now, total_bytes=0, cumulative=False):
    state = load(path)
    if state is None or state.get("source") != TABLES[instance]:
        return None
    if cumulative:
        # Sum every saved month: the display never resets and has no quota or expiry.
        row = dict.fromkeys(DIRECTIONS, 0)
        for saved in state["months"].values():
            if any(type(saved.get(key)) is not int or saved[key] < 0 for key in DIRECTIONS):
                return None
            for key in DIRECTIONS:
                row[key] += saved[key]
        fields = [f"{key}={row[key]}" for key in DIRECTIONS]
        if total_bytes:
            # Display-only cap so clients that hide usage without a total
            # (e.g. FlClash) still show it; counting never resets.
            fields.append(f"total={total_bytes}")
        return "; ".join(fields)
    row = state["months"].get(now.astimezone(BEIJING).strftime("%Y%m"))
    if row is None:
        row = dict.fromkeys(DIRECTIONS, 0) if total_bytes else None
    if row is None or any(type(row.get(key)) is not int or row[key] < 0 for key in DIRECTIONS):
        return None
    fields = [f"{key}={row[key]}" for key in DIRECTIONS]
    if total_bytes:
        fields.extend((f"total={total_bytes}", f"expire={int(calendar(now)[1].timestamp())}"))
    return "; ".join(fields)


def read_regular(path, max_bytes):
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("not a regular file")
        data = file.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError("file too large")
        return data


def handler(args):
    class Subscription(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_subscription(True)

        def do_HEAD(self):
            self.send_subscription(False)

        def send_subscription(self, send_body):
            fields = self.path.partition("?")[0].split("/")
            if len(fields) != 3 or fields[0] or not fields[1]:
                return self.send_error(404)
            file_name = unquote_to_bytes(fields[2])
            if file_name not in SUBSCRIPTIONS:
                return self.send_error(404)
            try:
                token = read_regular(args.config_dir / "subtoken.log", 1024).rstrip(b"\r\n")
                if not token or not hmac.compare_digest(token, unquote_to_bytes(fields[1])):
                    return self.send_error(404)
                body = read_regular(args.config_dir / file_name.decode("ascii"), 8 * 1024 * 1024)
            except (OSError, ValueError):
                return self.send_error(404)
            if not body:
                return self.send_error(503)
            usage = None
            total_bytes = getattr(args, "total_bytes", 0)
            cumulative = getattr(args, "display", "monthly") == "cumulative"
            if file_name == b"clmi.yaml" or total_bytes or cumulative:
                try:
                    usage = userinfo(args.state, args.instance, dt.datetime.now(BEIJING),
                                     total_bytes, cumulative)
                except (OSError, ValueError, TypeError, KeyError, AttributeError):
                    pass  # A statistics failure must not break subscription downloads.
            self.send_response(200)
            self.send_header("Content-Type", SUBSCRIPTIONS[file_name])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "private, no-store")
            if usage is not None:
                self.send_header("Subscription-Userinfo", usage)
            self.end_headers()
            if send_body:
                self.wfile.write(body)

        def log_message(self, *_):
            pass  # Never log the subscription token, including malformed requests.

    return Subscription


class SubscriptionServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    request_queue_size = 32
    daemon_threads = True

    def __init__(self, address, request_handler):
        self.address_family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
        self.slots = threading.BoundedSemaphore(self.request_queue_size)
        super().__init__(address, request_handler)

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, *_):
        pass


def port(raw):
    value = int(raw)
    if not 1 <= value <= 65535:
        raise ValueError("port must be in 1..65535")
    return value


def nonnegative_int(raw):
    value = int(raw)
    if value < 0:
        raise ValueError("value must not be negative")
    return value


def ports(raw):
    return {port(item) for item in raw.split(",")} if raw else set()


def serve(args):
    listen_port = port(read_regular(args.config_dir / "subport.log", 64).strip())
    with SubscriptionServer((str(args.bind), listen_port), handler(args)) as server:
        server.serve_forever()


def detach_iptables(args):
    with args.state.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        current = load(args.state)
        if current and (current.get("source") != TABLES[args.instance] or current.get("backend", "nft") != "iptables"):
            raise ValueError("the selected state does not belong to this iptables deployment")
        families = FAMILIES[args.family or "both"]
        if current and current.get("families") not in (None, list(families)):
            raise ValueError("select the same IP families as the iptables deployment")
        Legacy(args.instance, families).detach()
        if current:
            current.pop("families", None)
            current["previous"] = {}
            persist(args.state, current)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    for name in ("track", "serve", "detach-iptables"):
        command = commands.add_parser(name)
        command.add_argument("--instance", choices=TABLES, required=True)
        command.add_argument("--state", type=Path, required=True)
        if name == "track":
            command.add_argument("--tcp", type=ports, default="", help="comma-separated proxy TCP ports")
            command.add_argument("--udp", type=ports, default="", help="comma-separated proxy UDP ports")
            command.add_argument("--backend", choices=("", "auto", "nft", "iptables"), default="auto")
            command.add_argument("--interface", default="", help="count this network interface instead of proxy ports")
        if name in ("track", "detach-iptables"):
            command.add_argument("--family", choices=("", "both", "ipv4", "ipv6"), default="both")
        if name == "serve":
            command.add_argument("--config-dir", type=Path, required=True)
            command.add_argument("--bind", type=ipaddress.ip_address, default="0.0.0.0")
            command.add_argument("--total-bytes", type=nonnegative_int, default=0,
                                 help="monthly quota in bytes; also returns next-month expiry")
            command.add_argument("--display", choices=("monthly", "cumulative"), default="monthly",
                                 help="cumulative sums all saved months, with no quota or expiry")
    args = parser.parse_args()
    if args.command is None:
        parser.error("select track, serve or detach-iptables")
    try:
        {"track": track, "serve": serve, "detach-iptables": detach_iptables}[args.command](args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{args.command}: {exc}\n")


if __name__ == "__main__":
    main()
