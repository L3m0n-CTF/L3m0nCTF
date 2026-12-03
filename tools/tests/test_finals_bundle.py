"""finals/bundle: carry every image to servers that have no internet, and prove on arrival that each one is there under the name the stack asks for.

The instancer and the compose files ask for images by `name@sha256:digest`. A plain `docker save` / `docker load` keeps that identity only when the Docker
on the receiving side uses the containerd image store; the loader checks every reference and says so when it is not the case.
These tests need Docker and the internet (they pull one tiny image), so they skip when either is missing. On Windows they run only when L3MON_TEST_BASH
points at Git Bash (the bash that is first on the path there may be WSL's, which has no Docker).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
MAKE = ROOT / "finals" / "bundle" / "make-bundle.sh"
LOAD = ROOT / "finals" / "bundle" / "load-bundle.sh"
BASH = os.environ.get("L3MON_TEST_BASH") or "bash"
SMALL = "alpine:3.20"


def posix(p: Path) -> str:
    return p.as_posix()


def docker_ok() -> bool:
    if shutil.which("docker") is None:
        return False
    return subprocess.run(["docker", "info"], capture_output=True).returncode == 0


needs_docker = pytest.mark.skipif(
    (sys.platform.startswith("win") and not os.environ.get("L3MON_TEST_BASH")) or not docker_ok(),
    reason="needs Docker, and on Windows L3MON_TEST_BASH set to Git Bash",
)


def run(script: Path, *args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run([BASH, posix(script), *args], capture_output=True, text=True, timeout=timeout, cwd=ROOT)


def test_both_scripts_are_valid_bash_with_unix_line_endings():
    for script in (MAKE, LOAD):
        data = script.read_bytes()
        assert data.startswith(b"#!/usr/bin/env bash\n") and b"\r" not in data
    for rel in ("finals/bundle/make-bundle.sh", "finals/bundle/load-bundle.sh"):
        r = subprocess.run([BASH, "-n", rel], cwd=ROOT, capture_output=True, text=True)
        if r.returncode == 127 or "No such file" in r.stderr:
            pytest.skip("this bash cannot read the repository path")
        assert r.returncode == 0, r.stderr


@pytest.fixture(scope="module")
def digest_ref() -> str:
    if not docker_ok():
        pytest.skip("needs Docker")
    if subprocess.run(["docker", "pull", "-q", SMALL], capture_output=True).returncode != 0:
        pytest.skip("cannot pull the small test image (no internet)")
    out = subprocess.run(["docker", "image", "inspect", SMALL, "--format", "{{index .RepoDigests 0}}"], capture_output=True, text=True).stdout.strip()
    assert re.fullmatch(r"alpine@sha256:[0-9a-f]{64}", out), out
    return out.replace("alpine@", f"{SMALL}@")


def containerd_store() -> bool:
    out = subprocess.run(["docker", "info", "--format", "{{.DriverStatus}}"], capture_output=True, text=True).stdout
    return "io.containerd.snapshotter.v1" in out


@needs_docker
def test_a_bundle_round_trips_and_every_reference_resolves_afterwards(tmp_path, digest_ref):
    refs = tmp_path / "refs.txt"
    refs.write_text(f"# one reference per line\n{digest_ref}\n", encoding="utf-8")
    out = tmp_path / "bundle"
    made = run(MAKE, "--refs-file", posix(refs), "--out", posix(out))
    assert made.returncode == 0, made.stdout + made.stderr
    for name in ("images.tar", "manifest.txt", "SHA256SUMS", "load-bundle.sh"):
        assert (out / name).is_file(), name
    assert digest_ref in (out / "manifest.txt").read_text(encoding="utf-8")

    subprocess.run(["docker", "rmi", "-f", digest_ref, SMALL], capture_output=True)
    loaded = run(out / "load-bundle.sh", "--dir", posix(out))
    if containerd_store():
        assert loaded.returncode == 0, loaded.stdout + loaded.stderr
        assert f"PASS  {digest_ref}" in loaded.stdout
        ran = subprocess.run(["docker", "run", "--rm", "--pull", "never", digest_ref, "echo", "ok"], capture_output=True, text=True)
        assert ran.returncode == 0 and ran.stdout.strip() == "ok", "the loaded image must start with no network"
    else:
        assert loaded.returncode == 1
        assert "containerd image store" in loaded.stdout + loaded.stderr, "the classic image store must be named as the reason"


@needs_docker
def test_a_damaged_bundle_is_refused_before_anything_is_loaded(tmp_path, digest_ref):
    refs = tmp_path / "refs.txt"
    refs.write_text(f"{digest_ref}\n", encoding="utf-8")
    out = tmp_path / "bundle"
    assert run(MAKE, "--refs-file", posix(refs), "--out", posix(out)).returncode == 0
    with open(out / "images.tar", "ab") as f:
        f.write(b"tampered")
    loaded = run(out / "load-bundle.sh", "--dir", posix(out))
    assert loaded.returncode == 1
    assert "checksum" in (loaded.stdout + loaded.stderr).lower()


@needs_docker
def test_an_image_that_is_missing_locally_stops_the_bundle_with_the_way_to_build_it(tmp_path):
    refs = tmp_path / "refs.txt"
    refs.write_text("l3mon/never-built:dev\n", encoding="utf-8")
    made = run(MAKE, "--refs-file", posix(refs), "--out", posix(tmp_path / "b"))
    assert made.returncode == 1
    assert "l3mon/never-built:dev" in made.stdout + made.stderr and "build" in (made.stdout + made.stderr).lower()


def test_unknown_options_and_missing_arguments_are_refused_with_the_usage(tmp_path):
    for script, args in ((MAKE, ["--out"]), (MAKE, []), (MAKE, ["--frobnicate"]), (LOAD, ["--frobnicate"])):
        r = run(script, *args, timeout=60)
        if r.returncode == 127:
            pytest.skip("this bash cannot run the script")
        assert r.returncode == 2, (script.name, args, r.stdout, r.stderr)
        assert "usage:" in (r.stdout + r.stderr).lower()
