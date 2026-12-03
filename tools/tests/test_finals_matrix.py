"""The network matrix: what each source must and must not reach, derived from the same settings as the firewall, so the two cannot drift apart.

`finals matrix` prints one line per probe (address, port, through|blocked, label); finals/network-check.sh probes them from the machine it runs on.
"through" means packets get there (a connection is accepted or refused); "blocked" means nothing answers (the firewall drops).
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from l3mon import cli, finals  # noqa: E402

EXAMPLE = ROOT / "finals" / "finals.env.example"


def cfg(**changes) -> dict:
    c = finals.load(EXAMPLE)
    c.update(changes)
    return c


def expect(source: str, ip: str, port: int, **changes) -> str:
    rows = finals.expected_matrix(cfg(**changes), source)
    found = [e for (a, p, e, _label) in rows if a == ip and p == port]
    assert found, f"no probe for {ip}:{port} from {source}"
    assert len(set(found)) == 1
    return found[0]


def test_participants_reach_the_primary_website_and_the_load_balancer_only():
    c = cfg()
    for vlan in ("participant2", "participant3"):
        assert expect(vlan, c["S1_IP"], 443) == "through"
        for port in (3000, 3499, 3999):
            assert expect(vlan, c["S3_IP"], port) == "through"
        assert expect(vlan, c["S2_IP"], 443) == "blocked", "the standby does not serve players until a failover"
        for ip in (c["S1_IP"], c["S2_IP"], c["S3_IP"], c["S4_IP"], c["S5_IP"], c["S6_IP"]):
            assert expect(vlan, ip, 22) == "blocked"
            assert expect(vlan, ip, 9999) == "blocked"
        assert expect(vlan, c["S1_IP"], 3306) == "blocked"
        for ip in (c["S4_IP"], c["S5_IP"], c["S6_IP"]):
            assert expect(vlan, ip, 3000) == "blocked", "challenge hosts are only reachable through the load balancer"


def test_a_standby_that_is_switched_to_serving_opens_https_to_participants():
    c = cfg(STANDBY_SERVES="yes")
    assert expect("participant2", c["S2_IP"], 443, STANDBY_SERVES="yes") == "through"
    assert "dport 443" in finals.render_firewall(c, "s2") and cfg()["VLAN2_SUBNET"] in finals.render_firewall(c, "s2")


def test_a_challenge_host_sends_logs_and_asks_for_names_but_talks_to_no_other_challenge_host():
    c = cfg()
    assert expect("s4", c["S3_IP"], int(c["SYSLOG_PORT"])) == "through"
    assert expect("s4", c["S3_IP"], int(c["LOKI_PORT"])) == "through"
    assert expect("s4", c["S1_IP"], 53) == "through"
    assert expect("s4", c["S5_IP"], int(c["AGENT_PORT"])) == "blocked"
    assert expect("s4", c["S1_IP"], 443) == "blocked"
    assert expect("s4", c["S1_IP"], 3306) == "blocked"


def test_the_platform_manages_the_challenge_hosts_and_the_load_balancer_reaches_their_ports():
    c = cfg()
    for ip in (c["S4_IP"], c["S5_IP"], c["S6_IP"]):
        assert expect("s1", ip, int(c["AGENT_PORT"])) == "through"
        assert expect("s2", ip, int(c["AGENT_PORT"])) == "through", "the standby must be able to manage the challenge hosts after it takes over"
        assert expect("s1", ip, 3000) == "blocked", "S1 does not use the participants' port range"
        assert expect("s3", ip, 3000) == "through"
        assert expect("s3", ip, 3999) == "through"
        assert expect("s3", ip, 22) == "blocked"


def test_the_two_website_servers_replicate_the_database_to_each_other_only():
    c = cfg()
    assert expect("s1", c["S2_IP"], 3306) == "through"
    assert expect("s2", c["S1_IP"], 3306) == "through"
    assert expect("s3", c["S1_IP"], 3306) == "blocked"
    assert expect("s4", c["S1_IP"], 3306) == "blocked"


def test_ssh_is_blocked_between_servers_because_only_the_admin_range_may_connect():
    c = cfg()
    for src in ("s1", "s2", "s3", "s4", "s5", "s6"):
        for dst in ("s1", "s2", "s3", "s4", "s5", "s6"):
            if src != dst:
                assert expect(src, c[f"{dst.upper()}_IP"], 22) == "blocked", f"{src}->{dst}"


def test_every_probe_line_is_well_formed_and_never_aims_at_the_source_itself():
    c = cfg()
    for source in ("s1", "s4", "participant2"):
        rows = finals.expected_matrix(c, source)
        assert len(rows) >= 20
        for addr, port, e, label in rows:
            assert 1 <= port <= 65535 and e in ("through", "blocked") and label
            if source.startswith("s"):
                assert addr != c[f"{source.upper()}_IP"]


def test_an_unknown_source_is_refused():
    with pytest.raises(finals.FinalsError):
        finals.expected_matrix(cfg(), "laptop")


def test_the_command_line_prints_the_matrix(tmp_path, capsys):
    f = tmp_path / "f.env"
    f.write_bytes(EXAMPLE.read_bytes())
    assert cli.main(["finals", "matrix", str(f), "--from", "participant2"]) == 0
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln and not ln.startswith("#")]
    assert lines and all(len(ln.split(None, 3)) == 4 for ln in lines)
    assert f"{cfg()['S1_IP']} 443 through " in "\n".join(lines) + " "
    assert cli.main(["finals", "matrix", str(f), "--from", "nobody"]) == 1
