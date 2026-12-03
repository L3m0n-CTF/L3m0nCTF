"""finals/network-check.sh: probes a network matrix from the machine it runs on and reports PASS or FAIL per line.

The machine under test is this one, so the probes aim at a listener the test starts on the loopback address.
"""
from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "finals" / "network-check.sh"

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="probes through bash's /dev/tcp on Linux")


def run(*args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, timeout=timeout)


@pytest.fixture()
def listener():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(8)
    yield s.getsockname()[1]
    s.close()


def matrix(tmp_path: Path, text: str) -> str:
    f = tmp_path / "m.txt"
    f.write_text(text, encoding="utf-8")
    return str(f)


def test_the_script_is_valid_bash_with_unix_line_endings():
    data = SCRIPT.read_bytes()
    assert data.startswith(b"#!/usr/bin/env bash\n") and b"\r" not in data
    assert subprocess.run(["bash", "-n", "finals/network-check.sh"], cwd=ROOT, capture_output=True, text=True).returncode == 0


@linux_only
def test_an_open_port_passes_when_it_is_expected_through(tmp_path, listener):
    r = run("--matrix", matrix(tmp_path, f"# comment\n\n127.0.0.1 {listener} through test-open\n"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "PASS" in r.stdout and "1 probes, 0 failed" in r.stdout


@linux_only
def test_an_open_port_fails_when_it_was_expected_blocked(tmp_path, listener):
    r = run("--matrix", matrix(tmp_path, f"127.0.0.1 {listener} blocked should-not-be-reachable\n"))
    assert r.returncode == 1
    assert "FAIL" in r.stdout and "got through" in r.stdout and "should-not-be-reachable" in r.stdout and "1 failed" in r.stdout


@linux_only
def test_several_probes_are_reported_in_the_order_of_the_matrix(tmp_path, listener):
    text = "".join(f"127.0.0.1 {listener} through line{i}\n" for i in range(5))
    r = run("--matrix", matrix(tmp_path, text), "--parallel", "3")
    assert r.returncode == 0
    order = [ln.split()[-1] for ln in r.stdout.splitlines() if ln.startswith("PASS")]
    assert order == [f"line{i}" for i in range(5)]


@linux_only
def test_only_failures_hides_the_passes(tmp_path, listener):
    r = run("--matrix", matrix(tmp_path, f"127.0.0.1 {listener} through ok\n127.0.0.1 {listener} blocked bad\n"), "--only-failures")
    assert r.returncode == 1 and "PASS" not in r.stdout and "bad" in r.stdout


@linux_only
@pytest.mark.parametrize("bad", [
    "127.0.0.1 80 maybe label\n",
    "127.0.0.1 99999 through label\n",
    "not-an-address 80 through label\n",
    "127.0.0.1 80 through\n",
    "# only comments\n",
])
def test_a_bad_matrix_is_refused_before_anything_is_probed(tmp_path, bad):
    r = run("--matrix", matrix(tmp_path, bad))
    assert r.returncode == 2, r.stdout + r.stderr


@linux_only
def test_options_are_checked(tmp_path):
    assert run().returncode == 2
    assert run("--matrix", str(tmp_path / "missing.txt")).returncode == 2
    assert run("--matrix", matrix(tmp_path, "127.0.0.1 80 through x\n"), "--timeout", "0").returncode == 2
    assert run("--frobnicate").returncode == 2
