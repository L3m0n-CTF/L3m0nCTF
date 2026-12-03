"""finals/firewall.sh: load a server's firewall with a safety net, so that a wrong rule on a machine nobody can walk up to removes itself.

`apply` loads the rules and starts a timer that deletes them again; only `confirm`, run from a NEW session that still works, cancels the timer
and keeps the rules (also after a reboot). These tests load real rules, so they need Linux, root and nft; they only touch the table
`inet l3mon_finals` and remove it again.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "finals" / "firewall.sh"
EXAMPLE = ROOT / "finals" / "finals.env.example"

real = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("nft") is None or not hasattr(os, "geteuid") or os.geteuid() != 0,
    reason="loads real firewall rules: needs Linux, nft and root",
)


def sh(*args: str, state: Path, check_env: dict | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    env = {**os.environ, "L3MON_FINALS_STATE": str(state), "L3MON_FINALS_NO_SYSTEMD": "1", **(check_env or {})}
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=timeout)


def table_exists() -> bool:
    return subprocess.run(["nft", "list", "table", "inet", "l3mon_finals"], capture_output=True).returncode == 0


@pytest.fixture()
def clean():
    subprocess.run(["nft", "delete", "table", "inet", "l3mon_finals"], capture_output=True)
    yield
    subprocess.run(["bash", str(SCRIPT), "revert"], capture_output=True, env={**os.environ, "L3MON_FINALS_NO_SYSTEMD": "1"})
    subprocess.run(["nft", "delete", "table", "inet", "l3mon_finals"], capture_output=True)


def test_the_script_is_valid_bash_with_unix_line_endings():
    data = SCRIPT.read_bytes()
    assert data.startswith(b"#!/usr/bin/env bash\n") and b"\r" not in data
    r = subprocess.run(["bash", "-n", "finals/firewall.sh"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs Linux")
def test_an_unknown_command_or_a_missing_role_is_refused_with_the_usage(tmp_path):
    for args in (["explode"], ["show", "--config", str(EXAMPLE)], ["apply"]):
        r = sh(*args, state=tmp_path)
        assert r.returncode == 2, args
        assert "usage:" in (r.stdout + r.stderr).lower()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs Linux")
def test_show_prints_the_rules_of_the_role(tmp_path):
    r = sh("show", "--config", str(EXAMPLE), "--role", "s3", "--allow-unconfirmed", state=tmp_path)
    assert r.returncode == 0, r.stderr
    assert "table inet l3mon_finals {" in r.stdout and "3000-3999" in r.stdout


@real
def test_apply_refuses_values_that_are_not_confirmed_with_icts(tmp_path, clean):
    r = sh("apply", "--config", str(EXAMPLE), "--role", "s3", state=tmp_path)
    assert r.returncode == 1
    assert "CONFIRMED_WITH_ICTS" in r.stdout + r.stderr
    assert not table_exists()


def forwarding(tmp_path: Path, value: str) -> dict:
    """A stand-in for /proc/sys/net/ipv4/ip_forward, so the tests do not depend on this machine's settings."""
    f = tmp_path / "ip_forward"
    f.write_text(value + "\n")
    return {"L3MON_FINALS_IP_FORWARD_FILE": str(f)}


@real
def test_the_load_balancer_is_not_loaded_while_ip_forwarding_is_off(tmp_path, clean):
    r = sh("apply", "--config", str(EXAMPLE), "--role", "s3", "--allow-unconfirmed", state=tmp_path, check_env=forwarding(tmp_path, "0"))
    assert r.returncode == 1
    assert "ip_forward=1" in r.stdout + r.stderr and "Nothing was loaded" in r.stdout + r.stderr
    assert not table_exists(), "nothing may be loaded when the load balancer could not work"
    assert not (tmp_path / "revert.pid").exists(), "and no timer is left behind"


@real
def test_only_the_load_balancer_needs_ip_forwarding(tmp_path, clean):
    r = sh("apply", "--config", str(EXAMPLE), "--role", "s4", "--allow-unconfirmed", "--revert-after", "3", state=tmp_path, check_env=forwarding(tmp_path, "0"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert sh("revert", state=tmp_path).returncode == 0


@real
def test_unconfirmed_rules_remove_themselves_when_nobody_confirms(tmp_path, clean):
    r = sh("apply", "--config", str(EXAMPLE), "--role", "s3", "--allow-unconfirmed", "--revert-after", "3", state=tmp_path, check_env=forwarding(tmp_path, "1"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "confirm" in r.stdout and table_exists()
    for _ in range(40):
        if not table_exists():
            break
        time.sleep(0.25)
    assert not table_exists(), "the safety timer must remove the rules"
    assert not (tmp_path / "revert.pid").exists()


@real
def test_confirm_keeps_the_rules_and_revert_removes_them(tmp_path, clean):
    r = sh("apply", "--config", str(EXAMPLE), "--role", "s4", "--allow-unconfirmed", "--revert-after", "4", state=tmp_path)
    assert r.returncode == 0, r.stdout + r.stderr
    c = sh("confirm", "--role", "s4", state=tmp_path)
    assert c.returncode == 0, c.stdout + c.stderr
    time.sleep(6)
    assert table_exists(), "a confirmed ruleset must outlive the timer"
    assert (tmp_path / "s4.nft").is_file() and oct((tmp_path / "s4.nft").stat().st_mode & 0o777) == "0o600"
    v = sh("revert", state=tmp_path)
    assert v.returncode == 0 and not table_exists()


@real
def test_confirm_without_anything_applied_says_so(tmp_path, clean):
    c = sh("confirm", "--role", "s4", state=tmp_path)
    assert c.returncode == 1
    assert "nothing" in (c.stdout + c.stderr).lower()


@real
def test_applying_twice_replaces_the_table_and_keeps_one_timer(tmp_path, clean):
    for _ in range(2):
        r = sh("apply", "--config", str(EXAMPLE), "--role", "s5", "--allow-unconfirmed", "--revert-after", "30", state=tmp_path)
        assert r.returncode == 0, r.stdout + r.stderr
    out = subprocess.run(["nft", "list", "table", "inet", "l3mon_finals"], capture_output=True, text=True).stdout
    assert out.count("chain input") == 1
    assert sh("revert", state=tmp_path).returncode == 0 and not table_exists()
