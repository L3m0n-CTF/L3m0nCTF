"""finals/survey.sh: the read-only survey of a server that the owner runs on each Amrita VM and pastes back.

Access to those servers is gated, so the survey is the one way the team learns what is really there (operating system, size,
disks, Docker, clock, network, what is reachable) before anything is installed. It must therefore never change a thing on the
machine, never print a secret, and always finish with a summary block that can be read by eye or by a script.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "finals" / "survey.sh"

# Anything that would change the machine. The survey may write exactly one file: its own report.
FORBIDDEN = [
    r"\brm\b", r"\bmv\b", r"\bchmod\s+(?!600)", r"\bchown\b", r"\bapt(-get)?\s+(install|remove|update|upgrade)\b", r"\bdpkg\s+-i\b",
    r"\bpip3?\s+install\b", r"\bsystemctl\s+(start|stop|restart|enable|disable|reload|mask)\b", r"\bservice\s+\S+\s+(start|stop|restart)\b",
    r"\biptables\s+(-[ADIFXZNP]\b|--(append|delete|insert|flush|new-chain|policy))", r"\bnft\s+(add|delete|flush|insert|replace|create)\b",
    r"\bsysctl\s+-w\b", r"\bdocker\s+(run|pull|rm|rmi|stop|start|kill|exec|build|push|system\s+prune)\b", r"\bdocker\s+compose\s+(?!version\b)",
    r"\bcurl\b", r"\bwget\b",
    r"\bsudo\s+(?!-n\s+true)", r"\buseradd\b", r"\bmount\b", r"\bumount\b", r"\bkill\b", r"\bhistory\b", r"\bprintenv\b", r"(?<![\w-])env\s*(\||$)",
    r"\bcat\s+/etc/(shadow|sudoers)", r"\.ssh/", r"\bset\s*(\||$)",
]


def code_lines() -> list[str]:
    return [ln for ln in SCRIPT.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]


def test_the_script_exists_and_has_unix_line_endings():
    data = SCRIPT.read_bytes()
    assert data.startswith(b"#!/usr/bin/env bash\n")
    assert b"\r" not in data


def test_the_script_is_valid_bash():
    # A relative path from the repository root works for every bash (Git Bash, WSL, Linux).
    r = subprocess.run(["bash", "-n", "finals/survey.sh"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("pattern", FORBIDDEN)
def test_the_script_contains_nothing_that_changes_the_machine(pattern):
    hits = [ln.strip() for ln in code_lines() if re.search(pattern, ln)]
    assert not hits, f"the survey must stay read-only; found {pattern!r} in: {hits}"


def test_the_script_never_reads_the_environment_wholesale():
    text = "\n".join(code_lines())
    assert "printenv" not in text and not re.search(r"(?<![\w-])env\s*(\||$)", text) and " declare -x" not in text


linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the survey reads Linux files and commands")


@linux_only
def test_a_run_writes_a_private_report_with_every_section_and_a_summary(tmp_path):
    out = tmp_path / "report.txt"
    env = {**os.environ, "L3MON_TEST_SECRET": "hunter2-must-not-appear", "AWS_SECRET_ACCESS_KEY": "also-must-not-appear"}
    r = subprocess.run(["bash", str(SCRIPT), "--no-probe", "--out", str(out)], capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, r.stderr
    assert out.is_file()
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    text = out.read_text(encoding="utf-8", errors="replace")
    assert "== SUMMARY ==" in r.stdout, "the report must also be shown on the screen"
    for section in ["SYSTEM", "CPU AND MEMORY", "DISKS", "CLOCK", "NETWORK", "SOFTWARE", "DOCKER", "FIREWALL", "LISTENING PORTS", "KERNEL SETTINGS", "REACHABILITY", "SUMMARY"]:
        assert f"== {section} ==" in text, f"missing section {section}"
    for key in ["hostname", "os", "kernel", "vcpu", "ram_mb", "swap_mb", "root_free_gb", "docker", "docker_image_store", "compose", "python3", "git", "clock_synced", "addresses", "default_gateway", "sudo_without_password", "internet"]:
        assert re.search(rf"^{key}: ", text, re.M), f"summary line missing: {key}"
    assert "hunter2-must-not-appear" not in text and "also-must-not-appear" not in text


@linux_only
def test_no_probe_makes_no_outbound_connection(tmp_path):
    out = tmp_path / "r.txt"
    r = subprocess.run(["bash", str(SCRIPT), "--no-probe", "--out", str(out)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0
    assert "skipped (--no-probe)" in out.read_text(encoding="utf-8", errors="replace")


@linux_only
def test_a_peer_that_does_not_answer_is_reported_not_fatal(tmp_path):
    out = tmp_path / "r.txt"
    r = subprocess.run(["bash", str(SCRIPT), "--no-probe", "--peer", "127.0.0.1:1", "--out", str(out)], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0
    assert re.search(r"127\.0\.0\.1:1\s+(closed|blocked)", out.read_text(encoding="utf-8", errors="replace"))


def _fake_docker(tmp_path, body: str) -> dict:
    """A `docker` program that answers like the test needs, put first on PATH."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    shim = bin_dir / "docker"
    shim.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
    shim.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}


def _summary(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    block = text.split("== SUMMARY ==", 1)[1]
    return dict(ln.split(": ", 1) for ln in block.splitlines() if ": " in ln)


@linux_only
def test_a_docker_that_answers_is_reported_with_its_versions(tmp_path):
    env = _fake_docker(tmp_path, '''
case "$*" in
  "version --format {{.Server.Version}}") echo 27.1.1 ;;
  "compose version --short") echo 2.29.0 ;;
  "info --format {{.DockerRootDir}}") echo /var/lib/docker ;;
  "info --format {{.DriverStatus}}") echo "[[driver-type io.containerd.snapshotter.v1]]" ;;
  "--version") echo "Docker version 27.1.1, build abc" ;;
esac
exit 0
''')
    out = tmp_path / "r.txt"
    r = subprocess.run(["bash", str(SCRIPT), "--no-probe", "--out", str(out)], capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, r.stderr
    facts = _summary(out)
    assert facts["docker"] == "27.1.1"
    assert facts["compose"] == "2.29.0"
    assert facts["docker_image_store"] == "containerd", "images loaded from a bundle keep their digest identity only with the containerd store"


@linux_only
def test_a_classic_image_store_is_named_in_the_summary(tmp_path):
    env = _fake_docker(tmp_path, '''
case "$*" in
  "version --format {{.Server.Version}}") echo 27.1.1 ;;
  "info --format {{.DriverStatus}}") echo "[[Backing Filesystem extfs] [Supports d_type true]]" ;;
esac
exit 0
''')
    out = tmp_path / "r.txt"
    assert subprocess.run(["bash", str(SCRIPT), "--no-probe", "--out", str(out)], capture_output=True, text=True, env=env, timeout=120).returncode == 0
    assert _summary(out)["docker_image_store"].startswith("classic")


@linux_only
def test_a_docker_that_cannot_be_reached_is_reported_plainly(tmp_path):
    env = _fake_docker(tmp_path, "exit 1\n")
    out = tmp_path / "r.txt"
    r = subprocess.run(["bash", str(SCRIPT), "--no-probe", "--out", str(out)], capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, r.stderr
    facts = _summary(out)
    assert facts["docker"].startswith("client only")
    assert "()" not in facts["docker"], "an empty version must not be printed as ()"
    assert facts["compose"] == "not installed"


@linux_only
def test_an_existing_report_file_is_never_overwritten(tmp_path):
    out = tmp_path / "mine.txt"
    out.write_text("keep me", encoding="utf-8")
    r = subprocess.run(["bash", str(SCRIPT), "--no-probe", "--out", str(out)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 1
    assert "already exists" in r.stderr
    assert out.read_text(encoding="utf-8") == "keep me"


@linux_only
@pytest.mark.parametrize("target_exists", [True, False], ids=["link-to-a-file", "dangling-link"])
def test_a_symbolic_link_is_never_followed_when_the_report_is_created(tmp_path, target_exists):
    """The survey is usually run as root. A planted link at the report path must not turn it into an overwrite of another file."""
    target = tmp_path / "victim.txt"
    if target_exists:
        target.write_text("important", encoding="utf-8")
    link = tmp_path / "report.txt"
    link.symlink_to(target)
    r = subprocess.run(["bash", str(SCRIPT), "--no-probe", "--out", str(link)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 1
    assert "already exists" in r.stderr
    if target_exists:
        assert target.read_text(encoding="utf-8") == "important"
    else:
        assert not target.exists(), "the link must not have been used to create the target"


@linux_only
def test_the_default_report_is_a_new_private_file_in_the_current_folder(tmp_path):
    r = subprocess.run(["bash", str(SCRIPT), "--no-probe"], capture_output=True, text=True, timeout=120, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    made = sorted(tmp_path.glob("l3mon-survey-*.txt"))
    assert len(made) == 1
    assert stat.S_IMODE(made[0].stat().st_mode) == 0o600
    assert "== SUMMARY ==" in made[0].read_text(encoding="utf-8", errors="replace")


@linux_only
def test_an_unknown_option_is_refused_with_the_usage(tmp_path):
    r = subprocess.run(["bash", str(SCRIPT), "--delete-everything"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 2
    assert "usage:" in (r.stdout + r.stderr).lower()
