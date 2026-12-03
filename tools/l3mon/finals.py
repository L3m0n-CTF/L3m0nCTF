"""The offline finals network: read and check finals.env, and render the firewall of each of the six servers.

The rules go into their own nftables table, `inet l3mon_finals`, and nothing is ever flushed, so Docker's own chains keep working. Every service
rule is written twice: once for processes on the host (the input hook) and once for Docker's published ports, which are rewritten before the
input hook and therefore pass the forward hook, where they are matched by their original destination (`ct original proto-dst`).
Standard library only.
"""
from __future__ import annotations

import ipaddress
from pathlib import Path

TABLE = "l3mon_finals"
ROLES = ("s1", "s2", "s3", "s4", "s5", "s6")
REQUIRED = [
    "VLAN1_SUBNET", "VLAN2_SUBNET", "VLAN3_SUBNET", "ADMIN_SSH_RANGE", "NTP_SERVER",
    "S1_IP", "S2_IP", "S3_IP", "S4_IP", "S5_IP", "S6_IP",
]
DEFAULTS = {
    "HTTPS_PORT": "443", "LB_PORT_RANGE": "3000-3999", "SYSLOG_PORT": "514", "NODE_EXPORTER_PORT": "9100",
    "GRAFANA_PORT": "8400", "PROMETHEUS_PORT": "9090", "LOKI_PORT": "8100", "AGENT_PORT": "8300", "ROUTER_PORT": "8090",
    "CONFIRMED_WITH_ICTS": "no", "STANDBY_SERVES": "no",
}
SLICE_KEYS = {"S4": "S4_PORTS", "S5": "S5_PORTS", "S6": "S6_PORTS"}
SERVICE_PORT_KEYS = ["HTTPS_PORT", "SYSLOG_PORT", "NODE_EXPORTER_PORT", "GRAFANA_PORT", "PROMETHEUS_PORT", "LOKI_PORT", "AGENT_PORT", "ROUTER_PORT"]
SERVERS = ["S1_IP", "S2_IP", "S3_IP", "S4_IP", "S5_IP", "S6_IP"]


class FinalsError(ValueError):
    pass


def load(path: Path) -> dict:
    """KEY=VALUE lines; `#` starts a comment. Read as text, never evaluated."""
    cfg: dict[str, str] = {}
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        line = raw.split(" #", 1)[0].strip() if not raw.lstrip().startswith("#") else ""
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        cfg[key.strip()] = value.strip()
    return cfg


def _get(cfg: dict, key: str) -> str:
    return cfg.get(key, DEFAULTS.get(key, ""))


def _network(value: str):
    return ipaddress.ip_network(value.strip(), strict=False)


def _port(value: str) -> int:
    if not value.isdigit() or not 1 <= int(value) <= 65535:
        raise ValueError(value)
    return int(value)


def _span(text: str) -> tuple[int, int]:
    lo_s, hi_s = text.split("-", 1)
    return _port(lo_s.strip()), _port(hi_s.strip())


def host_ports(cfg: dict) -> dict[str, tuple[int, int]]:
    """The slice of the participants' port range each challenge host serves, for example {'S4': (3000, 3399), ...}. The load balancer (S3) forwards a port to
    the host that owns its slice, so a port number alone tells which host an instance runs on. Without explicit S4_PORTS, S5_PORTS and S6_PORTS the range is
    cut into 40 %, 40 % and 20 % (S6 runs the fewer, heavier challenges)."""
    lo, hi = _span(_get(cfg, "LB_PORT_RANGE"))
    given = [k for k in SLICE_KEYS.values() if cfg.get(k, "").strip()]
    if given:
        if len(given) != 3:
            raise FinalsError("give S4_PORTS, S5_PORTS and S6_PORTS all together, or none of them")
        return {name: _span(cfg[key]) for name, key in SLICE_KEYS.items()}
    n = hi - lo + 1
    a_hi = lo + n * 2 // 5 - 1
    b_hi = a_hi + n * 2 // 5
    return {"S4": (lo, a_hi), "S5": (a_hi + 1, b_hi), "S6": (b_hi + 1, hi)}


def validate(cfg: dict, strict: bool = False) -> list[str]:
    """A list of plain sentences, one per problem; empty when the settings are usable. `strict` also demands the ICTS confirmation."""
    out: list[str] = []
    for key in REQUIRED:
        if not cfg.get(key, "").strip():
            out.append(f"{key} is missing")
    nets: dict[str, object] = {}
    for key in ("VLAN1_SUBNET", "VLAN2_SUBNET", "VLAN3_SUBNET"):
        if cfg.get(key):
            try:
                nets[key] = _network(cfg[key])
            except ValueError:
                out.append(f"{key} is not a network such as 10.20.1.0/24: {cfg[key]!r}")
    names = list(nets)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if nets[a].overlaps(nets[b]):
                out.append(f"{b} overlaps {a}: the three networks must be separate")
    if cfg.get("ADMIN_SSH_RANGE"):
        for part in cfg["ADMIN_SSH_RANGE"].split(","):
            try:
                if _network(part).prefixlen == 0:
                    out.append("ADMIN_SSH_RANGE must not be the whole internet (0.0.0.0/0)")
            except ValueError:
                out.append(f"ADMIN_SSH_RANGE has an entry that is not an address or network: {part.strip()!r}")
    if cfg.get("NTP_SERVER"):
        try:
            ipaddress.ip_address(cfg["NTP_SERVER"])
        except ValueError:
            out.append(f"NTP_SERVER must be an IP address (servers have no name server to ask before the time is right): {cfg['NTP_SERVER']!r}")
    seen: dict[str, str] = {}
    for key in SERVERS:
        if not cfg.get(key):
            continue
        try:
            ip = ipaddress.ip_address(cfg[key])
        except ValueError:
            out.append(f"{key} is not an IP address: {cfg[key]!r}")
            continue
        if "VLAN1_SUBNET" in nets and ip not in nets["VLAN1_SUBNET"]:
            out.append(f"{key} ({ip}) is outside VLAN1_SUBNET: the servers all sit in VLAN 1")
        if str(ip) in seen:
            out.append(f"{key} has the same address as {seen[str(ip)]}")
        seen[str(ip)] = key
    lb = None
    rng = _get(cfg, "LB_PORT_RANGE")
    try:
        lo_s, hi_s = rng.split("-", 1)
        lo, hi = _port(lo_s), _port(hi_s)
        if lo < 1024 or lo > hi or hi - lo + 1 > 2000:
            raise ValueError(rng)
        lb = (lo, hi)
    except ValueError:
        out.append(f"LB_PORT_RANGE must be two ports from 1024 up, low to high, at most 2000 of them (for example 3000-3999): {rng!r}")
    used: dict[int, str] = {}
    for key in SERVICE_PORT_KEYS:
        try:
            port = _port(_get(cfg, key))
        except ValueError:
            out.append(f"{key} is not a port number: {_get(cfg, key)!r}")
            continue
        if lb and lb[0] <= port <= lb[1]:
            out.append(f"{key} ({port}) falls inside LB_PORT_RANGE: that range belongs to the participants' challenge ports")
        if port in used:
            out.append(f"{key} uses port {port}, already used by {used[port]}")
        used.setdefault(port, key)
    if lb:
        try:
            spans = host_ports(cfg)
            for name, (a, b) in spans.items():
                if a > b or a < lb[0] or b > lb[1]:
                    out.append(f"{SLICE_KEYS[name]} ({a}-{b}) must lie inside LB_PORT_RANGE ({lb[0]}-{lb[1]}), low to high")
            ordered = sorted(spans.items(), key=lambda kv: kv[1])
            for (n1, (a1, b1)), (n2, (a2, b2)) in zip(ordered, ordered[1:]):
                if a2 <= b1:
                    out.append(f"{SLICE_KEYS[n2]} ({a2}-{b2}) overlaps {SLICE_KEYS[n1]} ({a1}-{b1}): each challenge host needs its own slice")
        except FinalsError as exc:
            out.append(f"S4_PORTS: {exc}")
        except ValueError:
            bad = [k for k in SLICE_KEYS.values() if cfg.get(k, "").strip()]
            out.append(f"{bad[0] if bad else 'S4_PORTS'} is not two ports written like 3000-3399")
    if strict and _get(cfg, "CONFIRMED_WITH_ICTS").lower() != "yes":
        out.append("CONFIRMED_WITH_ICTS is not yes: the values have not been confirmed with ICTS, so no firewall is built from them")
    return out


def _fmt(items: list[str]) -> str:
    items = list(dict.fromkeys(items))
    return items[0] if len(items) == 1 else "{ " + ", ".join(items) + " }"


def _admin(cfg: dict) -> list[str]:
    return [p.strip() for p in cfg["ADMIN_SSH_RANGE"].split(",") if p.strip()]


def _services(cfg: dict, role: str) -> list[tuple[str, str, list[str]]]:
    """(protocol, ports, allowed sources) for the services this role offers; each is opened for the host and for Docker's published ports."""
    ip = {n: cfg[f"{n.upper()}_IP"] for n in ROLES}
    v1, v2, v3 = cfg["VLAN1_SUBNET"], cfg["VLAN2_SUBNET"], cfg["VLAN3_SUBNET"]
    lb = _get(cfg, "LB_PORT_RANGE")
    admin = _admin(cfg)
    svc: list[tuple[str, str, list[str]]] = []
    if role in ("s1", "s2"):
        peer = ip["s2"] if role == "s1" else ip["s1"]
        # The standby (S2) opens HTTPS to participants only once it has taken over; until then only the crew may look at it.
        serves = role == "s1" or _get(cfg, "STANDBY_SERVES").lower() == "yes"
        svc.append(("tcp", _get(cfg, "HTTPS_PORT"), ([v2, v3] if serves else []) + admin))
        svc.append(("tcp", "3306", [peer]))
        svc.append(("udp", "53", [v1]))
        svc.append(("tcp", "53", [v1]))
    if role == "s3":
        svc.append(("tcp", lb, [v2, v3]))
        svc.append(("udp", _get(cfg, "SYSLOG_PORT"), [v1]))
        svc.append(("tcp", _get(cfg, "SYSLOG_PORT"), [v1]))
        svc.append(("tcp", _get(cfg, "LOKI_PORT"), [v1]))
        svc.append(("tcp", _get(cfg, "GRAFANA_PORT"), admin))
        svc.append(("tcp", _get(cfg, "PROMETHEUS_PORT"), admin))
    if role in ("s4", "s5", "s6"):
        svc.append(("tcp", lb, [ip["s3"]]))
        svc.append(("tcp", f"{{ {_get(cfg, 'AGENT_PORT')}, {_get(cfg, 'ROUTER_PORT')} }}", [ip["s1"], ip["s2"], ip["s3"]]))
    if role != "s3":
        svc.append(("tcp", _get(cfg, "NODE_EXPORTER_PORT"), [ip["s3"]]))
    return svc


def _egress(cfg: dict, role: str) -> list[tuple[list[str], str, str]]:
    """(destinations, protocol, ports) a server may start a connection to; replies are always allowed separately."""
    ip = {n: cfg[f"{n.upper()}_IP"] for n in ROLES}
    challenge = [ip["s4"], ip["s5"], ip["s6"]]
    ports = f"{{ {_get(cfg, 'AGENT_PORT')}, {_get(cfg, 'ROUTER_PORT')} }}"
    out: list[tuple[list[str], str, str]] = [([cfg["NTP_SERVER"]], "udp", "123")]
    if role != "s3":
        sl = _get(cfg, "SYSLOG_PORT")
        out += [([ip["s3"]], "udp", sl), ([ip["s3"]], "tcp", sl), ([ip["s3"]], "tcp", _get(cfg, "LOKI_PORT"))]
    if role not in ("s1", "s2"):
        out += [([ip["s1"], ip["s2"]], "udp", "53"), ([ip["s1"], ip["s2"]], "tcp", "53")]
    if role in ("s1", "s2"):
        out += [([ip["s2"] if role == "s1" else ip["s1"]], "tcp", "3306"), (challenge, "tcp", ports)]
    if role == "s3":
        out += [(challenge, "tcp", _get(cfg, "LB_PORT_RANGE")), (challenge, "tcp", ports)]
        out.append(([ip[n] for n in ROLES if n != "s3"], "tcp", _get(cfg, "NODE_EXPORTER_PORT")))
    return out


def _output(cfg: dict, role: str) -> list[str]:
    return [f"ip daddr {_fmt(dests)} {proto} dport {ports} accept" for dests, proto, ports in _egress(cfg, role)]


# --- the network matrix -----------------------------------------------------------------------------------------------------------------------

def _port_ranges(expr: str) -> list[tuple[int, int]]:
    out = []
    for part in expr.replace("{", " ").replace("}", " ").split(","):
        part = part.strip()
        if not part:
            continue
        lo, _, hi = part.partition("-")
        out.append((int(lo), int(hi or lo)))
    return out


def _port_in(expr: str, port: int) -> bool:
    return any(lo <= port <= hi for lo, hi in _port_ranges(expr))


def _source_net(cfg: dict, source: str):
    if source in ROLES:
        return ipaddress.ip_network(cfg[f"{source.upper()}_IP"] + "/32")
    if source in ("participant2", "participant3"):
        return _network(cfg["VLAN2_SUBNET" if source == "participant2" else "VLAN3_SUBNET"])
    raise FinalsError(f"unknown source {source!r}: use s1..s6, participant2 or participant3")


def _within(net, entries: list[str]) -> bool:
    return any(net.version == _network(e).version and net.subnet_of(_network(e)) for e in entries)


def expected_matrix(cfg: dict, source: str) -> list[tuple[str, int, str, str]]:
    """(address, port, 'through' | 'blocked', label) for every probe worth making from `source`. Built from the same service and egress tables as the firewall.
    Only TCP can be probed; 'through' means packets arrive (the connection is accepted or refused), 'blocked' means nothing answers."""
    src = _source_net(cfg, source)
    bad = validate(cfg)
    if bad:
        raise FinalsError("the settings are not usable: " + "; ".join(bad))
    probe_ports = {22, 9999}
    for role in ROLES:
        for proto, ports, _ in _services(cfg, role):
            if proto == "tcp":
                for lo, hi in _port_ranges(ports):
                    probe_ports.update({lo, (lo + hi) // 2, hi})
    for role in ROLES:
        for _, proto, ports in _egress(cfg, role):
            if proto == "tcp":
                for lo, hi in _port_ranges(ports):
                    probe_ports.update({lo, hi})
    rows = []
    for dest in ROLES:
        if dest == source:
            continue
        dest_ip = cfg[f"{dest.upper()}_IP"]
        services = [(ports, srcs) for proto, ports, srcs in _services(cfg, dest) if proto == "tcp"]
        out_rules = [(dests, ports) for dests, proto, ports in _egress(cfg, source) if proto == "tcp"] if source in ROLES else None
        for port in sorted(probe_ports):
            ingress = port == 22 and _within(src, _admin(cfg)) or any(_port_in(ports, port) and _within(src, srcs) for ports, srcs in services)
            egress_ok = True if out_rules is None else any(dest_ip in dests and _port_in(ports, port) for dests, ports in out_rules)
            rows.append((dest_ip, port, "through" if ingress and egress_ok else "blocked", f"{source}->{dest}"))
    return rows


def render_firewall(cfg: dict, role: str) -> str:
    """The nftables rules for one server, as a script that replaces its own table in one step."""
    if role not in ROLES:
        raise FinalsError(f"unknown role {role!r}: use one of {', '.join(ROLES)}")
    bad = validate(cfg)
    if bad:
        raise FinalsError("the settings are not usable: " + "; ".join(bad))
    v1 = cfg["VLAN1_SUBNET"]
    services = _services(cfg, role)
    host = [f"{proto} dport {ports} ip saddr {_fmt(src)} accept" for proto, ports, src in services]
    published = [f"meta l4proto {proto} ct original proto-dst {ports} ip saddr {_fmt(src)} accept" for proto, ports, src in services]
    i = " " * 8
    chain = lambda name, body: [f"    chain {name} {{"] + [f"{i}{ln}" for ln in body] + ["    }"]
    out = [f"table inet {TABLE}", f"delete table inet {TABLE}", f"table inet {TABLE} {{"]
    out += chain("input", [
        "type filter hook input priority -10; policy drop;",
        'iifname "lo" accept',
        "ct state invalid drop",
        "ct state established,related accept",
        f"ip saddr {v1} icmp type echo-request accept",
        f"tcp dport 22 ip saddr {_fmt(_admin(cfg))} accept",
    ] + host)
    out += chain("forward", [
        "type filter hook forward priority -10; policy accept;",
        "ct state established,related accept",
        "ct status dnat jump published",
        # Participants only ever start connections to a published port. Anything of theirs that is merely routed through this machine is dropped.
        f"ip saddr {{ {cfg['VLAN2_SUBNET']}, {cfg['VLAN3_SUBNET']} }} drop",
    ])
    out += chain("published", published + ["drop"])
    out += chain("output", [
        "type filter hook output priority -10; policy drop;",
        'oifname "lo" accept',
        "ct state established,related accept",
    ] + _output(cfg, role))
    if role == "s3":
        lb = _get(cfg, "LB_PORT_RANGE")
        challenge = [cfg["S4_IP"], cfg["S5_IP"], cfg["S6_IP"]]
        out += chain("lb_dnat", ["type nat hook prerouting priority dstnat;"] + [
            f"ip daddr {cfg['S3_IP']} tcp dport {a}-{b} dnat ip to {cfg[name + '_IP']}" for name, (a, b) in host_ports(cfg).items()
        ])
        out += chain("lb_snat", ["type nat hook postrouting priority srcnat;", f"ip daddr {_fmt(challenge)} tcp dport {lb} snat ip to {cfg['S3_IP']}"])
    out.append("}")
    return "\n".join(out) + "\n"
