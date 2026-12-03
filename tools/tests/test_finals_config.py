"""finals/finals.env and the per-role firewall: the settings of the offline finals network and the rules each server gets from them.

The rules live in their own nftables table (`inet l3mon_finals`) and never flush anything, so Docker's own chains are untouched. Docker's
published ports are matched in the forward hook by their ORIGINAL destination (they are rewritten before the input hook), which is why every
service rule is written twice, once for the host (input) and once for published container ports (forward).
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

from l3mon import cli, finals  # noqa: E402

EXAMPLE = ROOT / "finals" / "finals.env.example"
ROLES = ["s1", "s2", "s3", "s4", "s5", "s6"]


def example(**changes) -> dict:
    cfg = finals.load(EXAMPLE)
    cfg.update(changes)
    return cfg


def problems(**changes) -> list[str]:
    return finals.validate(example(**changes))


def test_the_example_loads_and_is_valid_apart_from_the_icts_confirmation():
    cfg = finals.load(EXAMPLE)
    assert finals.validate(cfg) == []
    assert any("CONFIRMED_WITH_ICTS" in p for p in finals.validate(cfg, strict=True)), "example values must never be accepted as real ones"
    assert finals.validate({**cfg, "CONFIRMED_WITH_ICTS": "yes"}, strict=True) == []


def test_a_settings_file_is_read_as_text_and_never_evaluated(tmp_path):
    f = tmp_path / "x.env"
    f.write_text("# a comment\nA=1\n\nB = two  # trailing comment\nC=$(touch /tmp/should-not-exist)\n", encoding="utf-8")
    assert finals.load(f) == {"A": "1", "B": "two", "C": "$(touch /tmp/should-not-exist)"}


@pytest.mark.parametrize("key", ["VLAN1_SUBNET", "VLAN2_SUBNET", "VLAN3_SUBNET", "ADMIN_SSH_RANGE", "S1_IP", "S2_IP", "S3_IP", "S4_IP", "S5_IP", "S6_IP", "NTP_SERVER"])
def test_every_required_setting_must_be_present(key):
    cfg = example()
    del cfg[key]
    assert any(key in p for p in finals.validate(cfg))


@pytest.mark.parametrize("change, expected", [
    ({"VLAN2_SUBNET": "10.20.2.0/33"}, "VLAN2_SUBNET"),
    ({"S4_IP": "10.20.1.999"}, "S4_IP"),
    ({"S4_IP": "10.30.9.4"}, "S4_IP"),            # outside the servers' network
    ({"S5_IP": "10.20.1.14"}, "S5_IP"),            # same address as S4
    ({"VLAN3_SUBNET": "10.20.2.0/24"}, "VLAN3_SUBNET"),  # overlaps VLAN 2
    ({"ADMIN_SSH_RANGE": "0.0.0.0/0"}, "ADMIN_SSH_RANGE"),
    ({"ADMIN_SSH_RANGE": "10.20.9.0/24, nonsense"}, "ADMIN_SSH_RANGE"),
    ({"LB_PORT_RANGE": "3999-3000"}, "LB_PORT_RANGE"),
    ({"LB_PORT_RANGE": "80-90"}, "LB_PORT_RANGE"),
    ({"GRAFANA_PORT": "3000"}, "GRAFANA_PORT"),    # inside the participants' range
    ({"LOKI_PORT": "3100"}, "LOKI_PORT"),
    ({"PROMETHEUS_PORT": "8400"}, "PROMETHEUS_PORT"),  # same as Grafana
    ({"NTP_SERVER": "ntp.example"}, "NTP_SERVER"),
    ({"HTTPS_PORT": "https"}, "HTTPS_PORT"),
])
def test_a_wrong_setting_is_named(change, expected):
    found = problems(**change)
    assert any(expected in p for p in found), found


def test_an_unknown_role_is_refused():
    with pytest.raises(finals.FinalsError):
        finals.render_firewall(example(), "s7")


@pytest.mark.parametrize("role", ROLES)
def test_every_role_is_default_deny_in_its_own_table_and_replaces_atomically(role):
    text = finals.render_firewall(example(), role)
    assert text.startswith("table inet l3mon_finals\ndelete table inet l3mon_finals\ntable inet l3mon_finals {")
    assert "flush ruleset" not in text, "Docker's rules must survive"
    for chain in ("input", "output"):
        assert re.search(rf"chain {chain} \{{\n\s+type filter hook {chain} priority -10; policy drop;", text), chain
    assert re.search(r"chain forward \{\n\s+type filter hook forward priority -10; policy accept;", text)
    assert "ct status dnat jump published" in text
    assert re.search(r"chain published \{.*?\n\s+drop\n\s+\}", text, re.S), "a published port nobody allowed is dropped"
    assert "0.0.0.0/0" not in text


@pytest.mark.parametrize("role", ROLES)
def test_ssh_is_open_to_the_admin_range_only(role):
    text = finals.render_firewall(example(ADMIN_SSH_RANGE="10.20.9.0/24, 10.20.8.5"), role)
    ssh = [ln.strip() for ln in text.splitlines() if "dport 22 " in ln]
    assert len(ssh) == 1 and "10.20.9.0/24" in ssh[0] and "10.20.8.5" in ssh[0] and ssh[0].endswith("accept")


def lines_with(text: str, needle: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines() if needle in ln]


def test_the_website_servers_serve_https_to_the_participant_vlans_only():
    cfg = example()
    s1 = lines_with(finals.render_firewall(cfg, "s1"), "dport 443")
    assert s1 and all(cfg["VLAN2_SUBNET"] in ln and cfg["VLAN3_SUBNET"] in ln for ln in s1)
    s2 = lines_with(finals.render_firewall(cfg, "s2"), "dport 443")
    assert s2 and all(cfg["VLAN2_SUBNET"] not in ln and cfg["ADMIN_SSH_RANGE"] in ln for ln in s2), "the standby is for the crew until it takes over"
    for role in ("s3", "s4", "s5", "s6"):
        assert not lines_with(finals.render_firewall(cfg, role), "dport 443"), role


def test_the_database_is_reachable_only_from_the_other_website_server():
    cfg = example()
    s1, s2 = finals.render_firewall(cfg, "s1"), finals.render_firewall(cfg, "s2")
    assert all(cfg["S2_IP"] in ln for ln in lines_with(s1, "dport 3306") if "accept" in ln and "daddr" not in ln)
    assert all(cfg["S1_IP"] in ln for ln in lines_with(s2, "dport 3306") if "accept" in ln and "daddr" not in ln)
    for role in ("s3", "s4", "s5", "s6"):
        assert not lines_with(finals.render_firewall(cfg, role), "3306"), role


def test_participants_reach_the_load_balancer_range_and_challenge_hosts_only_the_load_balancer():
    cfg = example()
    s3 = finals.render_firewall(cfg, "s3")
    lb = [ln for ln in lines_with(s3, "3000-3999") if "accept" in ln and "daddr" not in ln]
    assert lb and all(cfg["VLAN2_SUBNET"] in ln and cfg["VLAN3_SUBNET"] in ln for ln in lb)
    for role in ("s4", "s5", "s6"):
        text = finals.render_firewall(cfg, role)
        inbound = [ln for ln in lines_with(text, "3000-3999") if "accept" in ln and "daddr" not in ln]
        assert inbound and all(cfg["S3_IP"] in ln and cfg["VLAN2_SUBNET"] not in ln for ln in inbound), role
    for role in ("s1", "s2"):
        assert not lines_with(finals.render_firewall(cfg, role), "3000-3999"), role


def test_the_instancer_ports_of_a_challenge_host_are_open_to_the_platform_and_the_load_balancer_only():
    cfg = example()
    text = finals.render_firewall(cfg, "s4")
    for port in (cfg["AGENT_PORT"], cfg["ROUTER_PORT"]):
        rules = [ln for ln in lines_with(text, f"dport {{ {cfg['AGENT_PORT']}, {cfg['ROUTER_PORT']} }}") if "accept" in ln and "daddr" not in ln]
        assert rules and all(cfg["S1_IP"] in ln and cfg["S3_IP"] in ln for ln in rules), port


def test_published_container_ports_are_matched_by_their_original_destination():
    text = finals.render_firewall(example(), "s3")
    published = text.split("chain published {", 1)[1]
    assert "ct original proto-dst 3000-3999" in published
    assert "tcp dport 3000-3999" in text.split("chain published {", 1)[0], "the same service is also open for processes on the host"


def test_monitoring_and_logging_services_sit_on_s3_outside_the_participant_range():
    cfg = example()
    s3 = finals.render_firewall(cfg, "s3")
    assert lines_with(s3, f"dport {cfg['SYSLOG_PORT']}") and lines_with(s3, f"dport {cfg['LOKI_PORT']}")
    graf = [ln for ln in lines_with(s3, f"dport {cfg['GRAFANA_PORT']}") if "accept" in ln]
    assert graf and all(cfg["VLAN2_SUBNET"] not in ln for ln in graf), "the dashboards are for the crew only"
    for role in ("s1", "s2", "s4", "s5", "s6"):
        out = lines_with(finals.render_firewall(cfg, role), f"daddr {cfg['S3_IP']}")
        assert any(cfg["SYSLOG_PORT"] in ln for ln in out), f"{role} may send its logs to S3"


@pytest.mark.parametrize("role", ROLES)
def test_outbound_is_replies_logs_time_and_the_named_peers_only(role):
    cfg = example()
    text = finals.render_firewall(cfg, role)
    output = text.split("chain output {", 1)[1].split("\n    }\n", 1)[0]
    assert "ct state established,related accept" in output
    assert f"ip daddr {cfg['NTP_SERVER']} udp dport 123 accept" in output
    assert "ip daddr 0.0.0.0" not in output and "accept\n" in output
    for ln in output.splitlines():
        if "accept" in ln and "ct state" not in ln and "oif" not in ln:
            assert "daddr" in ln, f"an outbound rule without a destination: {ln.strip()}"


def test_the_command_line_checks_and_renders(tmp_path, capsys):
    cfg = tmp_path / "f.env"
    cfg.write_bytes(EXAMPLE.read_bytes())
    assert cli.main(["finals", "check", str(cfg)]) == 1, "the example is not confirmed with ICTS"
    assert "CONFIRMED_WITH_ICTS" in capsys.readouterr().out
    assert cli.main(["finals", "check", str(cfg), "--allow-unconfirmed"]) == 0
    assert cli.main(["finals", "firewall", str(cfg), "--role", "s3"]) == 0
    assert "table inet l3mon_finals" in capsys.readouterr().out
    assert cli.main(["finals", "firewall", str(cfg), "--role", "s9"]) == 1


@pytest.mark.skipif(not sys.platform.startswith("linux") or shutil.which("nft") is None, reason="needs Linux with nft")
@pytest.mark.parametrize("role", ROLES)
def test_nft_accepts_the_rendered_rules(role, tmp_path):
    """`nft -c` parses and checks the rules without loading them."""
    rules = tmp_path / "r.nft"
    rules.write_text(finals.render_firewall(example(), role), encoding="utf-8")
    r = subprocess.run(["nft", "-c", "-f", str(rules)], capture_output=True, text=True)
    if r.returncode != 0 and "Operation not permitted" in r.stderr:
        pytest.skip("nft needs root rights")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("path", ["finals/finals.env", "finals/matrix-s4.txt", "finals/matrix-participant2.txt", "l3mon-survey-s1-20261205-101500.txt", "finals/l3mon-survey-s1-20261205-101500.txt"])
def test_files_that_hold_real_addresses_can_never_be_committed(path):
    """A filled-in finals.env, a matrix and a survey report name the real servers; they stay on the machine that made them."""
    r = subprocess.run(["git", "check-ignore", "-q", path], cwd=ROOT)
    assert r.returncode == 0, f"{path} is not ignored by git"


def test_the_example_settings_file_is_not_ignored():
    assert subprocess.run(["git", "check-ignore", "-q", "finals/finals.env.example"], cwd=ROOT).returncode == 1


# --- S3 as the load balancer: each challenge host owns a slice of the participants' port range ------------------------------------------------

def test_the_default_slices_cover_the_range_without_overlap():
    slices = finals.host_ports(example())
    assert list(slices) == ["S4", "S5", "S6"]
    spans = sorted((lo, hi) for lo, hi in slices.values())
    assert spans[0][0] == 3000 and spans[-1][1] == 3999
    for (a_lo, a_hi), (b_lo, b_hi) in zip(spans, spans[1:]):
        assert a_hi + 1 == b_lo, "no gap and no overlap between the slices"


def test_explicit_slices_are_used_and_checked():
    assert finals.host_ports(example(S4_PORTS="3000-3099", S5_PORTS="3100-3199", S6_PORTS="3200-3999"))["S6"] == (3200, 3999)
    for change in ({"S4_PORTS": "2900-3100"}, {"S4_PORTS": "3100-3000"}, {"S5_PORTS": "3000-3500"}, {"S6_PORTS": "x"}):
        found = problems(**change)
        assert any(next(iter(change)) in p for p in found), (change, found)


def test_only_the_load_balancer_forwards_and_it_forwards_each_slice_to_its_host():
    cfg = example()
    s3 = finals.render_firewall(cfg, "s3")
    for name, (lo, hi) in finals.host_ports(cfg).items():
        assert f"ip daddr {cfg['S3_IP']} tcp dport {lo}-{hi} dnat ip to {cfg[name + '_IP']}" in s3
    assert f"ip daddr {{ {cfg['S4_IP']}, {cfg['S5_IP']}, {cfg['S6_IP']} }} tcp dport 3000-3999 snat ip to {cfg['S3_IP']}" in s3
    for role in ("s1", "s2", "s4", "s5", "s6"):
        text = finals.render_firewall(cfg, role)
        assert "dnat ip to" not in text and "snat ip to" not in text, role


@pytest.mark.parametrize("role", ROLES)
def test_participant_traffic_that_is_only_routed_through_a_server_is_dropped(role):
    cfg = example()
    text = finals.render_firewall(cfg, role)
    forward = text.split("chain forward {", 1)[1].split("chain published {", 1)[0]
    lines = [ln.strip() for ln in forward.splitlines()]
    jump = lines.index("ct status dnat jump published")
    assert lines[jump + 1] == f"ip saddr {{ {cfg['VLAN2_SUBNET']}, {cfg['VLAN3_SUBNET']} }} drop", "after the published ports, anything else of theirs is dropped"
