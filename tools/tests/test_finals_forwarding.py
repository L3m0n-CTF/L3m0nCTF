"""The load balancer for real: a participant, S3, S4 and S5 as four network namespaces, each loaded with its own rendered firewall.

A participant connects to S3 on a port; S3 forwards it to the challenge host that owns that port's slice and rewrites the source to its own address; every
firewall in the path is the one `l3mon finals firewall` renders. Needs Linux, root and `ip` with network namespace support; it only creates namespaces named l3t-*
and removes them again.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from l3mon import finals  # noqa: E402

EXAMPLE = ROOT / "finals" / "finals.env.example"


def can_run() -> bool:
    if not sys.platform.startswith("linux") or not hasattr(os, "geteuid") or os.geteuid() != 0:
        return False
    if shutil.which("ip") is None or shutil.which("nft") is None:
        return False
    r = subprocess.run(["ip", "netns", "add", "l3t-probe"], capture_output=True)
    subprocess.run(["ip", "netns", "del", "l3t-probe"], capture_output=True)
    return r.returncode == 0


pytestmark = pytest.mark.skipif(not can_run(), reason="needs Linux, root, ip and nft with network namespaces")

NS = ["l3t-p", "l3t-s3", "l3t-s4", "l3t-s5"]

SERVER = textwrap.dedent(
    """
    import socket, sys
    port, name = int(sys.argv[1]), sys.argv[2]
    s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", port)); s.listen(8)
    while True:
        c, peer = s.accept()
        c.sendall(f"{name}|{peer[0]}\\n".encode()); c.close()
    """
)

CLIENT = textwrap.dedent(
    """
    import socket, sys
    s = socket.socket(); s.settimeout(float(sys.argv[3]))
    try:
        s.connect((sys.argv[1], int(sys.argv[2]))); print(s.recv(100).decode().strip())
    except socket.timeout:
        print("blocked")
    except ConnectionRefusedError:
        print("refused")
    except OSError as e:
        print("error", e.errno)
    """
)


def sh(*args: str, ns: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    cmd = ["ip", "netns", "exec", ns, *args] if ns else list(args)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"{' '.join(cmd)}\n{r.stderr}")
    return r


def teardown() -> None:
    for n in NS:
        subprocess.run(["ip", "netns", "pidof", n], capture_output=True)
        subprocess.run(["ip", "netns", "del", n], capture_output=True)


@pytest.fixture()
def world(tmp_path):
    teardown()
    cfg = finals.load(EXAMPLE)
    for n in NS:
        sh("ip", "netns", "add", n)
        sh("ip", "link", "set", "lo", "up", ns=n)
    # participant (VLAN 2) <-> S3
    sh("ip", "link", "add", "l3tp0", "type", "veth", "peer", "name", "l3tp1")
    sh("ip", "link", "set", "l3tp0", "netns", "l3t-p"); sh("ip", "link", "set", "l3tp1", "netns", "l3t-s3")
    sh("ip", "addr", "add", "10.20.2.10/24", "dev", "l3tp0", ns="l3t-p"); sh("ip", "link", "set", "l3tp0", "up", ns="l3t-p")
    sh("ip", "addr", "add", "10.20.2.1/24", "dev", "l3tp1", ns="l3t-s3"); sh("ip", "link", "set", "l3tp1", "up", ns="l3t-s3")
    sh("ip", "route", "add", f"{cfg['S3_IP']}/32", "via", "10.20.2.1", ns="l3t-p")
    # S3 (VLAN 1) <-> S4 and S5 through a bridge in S3
    sh("ip", "link", "add", "br1", "type", "bridge", ns="l3t-s3")
    sh("ip", "addr", "add", f"{cfg['S3_IP']}/24", "dev", "br1", ns="l3t-s3"); sh("ip", "link", "set", "br1", "up", ns="l3t-s3")
    for host, ip_key in (("s4", "S4_IP"), ("s5", "S5_IP")):
        a, b = f"l3t{host}a", f"l3t{host}b"
        sh("ip", "link", "add", a, "type", "veth", "peer", "name", b)
        sh("ip", "link", "set", a, "netns", "l3t-s3"); sh("ip", "link", "set", b, "netns", f"l3t-{host}")
        sh("ip", "link", "set", a, "master", "br1", "up", ns="l3t-s3")
        sh("ip", "addr", "add", f"{cfg[ip_key]}/24", "dev", b, ns=f"l3t-{host}"); sh("ip", "link", "set", b, "up", ns=f"l3t-{host}")
    sh("sysctl", "-qw", "net.ipv4.ip_forward=1", ns="l3t-s3")
    # each machine loads ITS OWN rendered rules
    for role in ("s3", "s4", "s5"):
        rules = tmp_path / f"{role}.nft"
        rules.write_text(finals.render_firewall(cfg, role), encoding="utf-8")
        sh("nft", "-f", str(rules), ns=f"l3t-{role}")
    servers = []
    for host, port in (("s4", 3050), ("s5", 3500)):
        servers.append(subprocess.Popen(["ip", "netns", "exec", f"l3t-{host}", sys.executable, "-c", SERVER, str(port), host]))
    time.sleep(0.8)
    try:
        yield cfg
    finally:
        for p in servers:
            p.terminate()
        for p in servers:
            p.wait(timeout=5)
        teardown()
        subprocess.run(["ip", "link", "del", "l3tp0"], capture_output=True)


def connect(ip: str, port: int, timeout: float = 2.5) -> str:
    return sh(sys.executable, "-c", CLIENT, ip, str(port), str(timeout), ns="l3t-p").stdout.strip()


def test_a_participant_reaches_the_host_that_owns_the_port_and_that_host_sees_only_the_load_balancer(world):
    cfg = world
    assert connect(cfg["S3_IP"], 3050) == f"s4|{cfg['S3_IP']}", "slice of S4: forwarded to S4, source rewritten to S3"
    assert connect(cfg["S3_IP"], 3500) == f"s5|{cfg['S3_IP']}", "slice of S5: forwarded to S5"


def test_a_participant_gets_nothing_else_from_the_load_balancer(world):
    cfg = world
    assert connect(cfg["S3_IP"], 22) == "blocked", "ssh is for the admin range only"
    assert connect(cfg["S3_IP"], 443) == "blocked"
    assert connect(cfg["S3_IP"], 8400) == "blocked", "the dashboards are for the crew"
    assert connect(cfg["S3_IP"], 2999) == "blocked", "just below the participants' range"
    assert connect(cfg["S3_IP"], 4000) == "blocked", "just above it"


def test_a_challenge_host_does_not_answer_anyone_but_the_load_balancer(world):
    cfg = world
    sh("ip", "route", "add", f"{cfg['S4_IP']}/32", "via", "10.20.2.1", ns="l3t-p")
    assert connect(cfg["S4_IP"], 3050) == "blocked", "a participant cannot reach S4 directly, even where a route exists"
