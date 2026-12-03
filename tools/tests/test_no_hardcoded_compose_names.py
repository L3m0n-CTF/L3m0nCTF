"""No code or test writes out the name of a compose container, network or volume.

Compose builds those names from the project: `<project>-<service>-1`, `<project>_<network>`, `<project>_<volume>`. The project is whatever COMPOSE_PROJECT_NAME or
`-p` says, and the compose file's own `name:` only when neither does. `l3mon-router-1` written into a script or a test is therefore true on one machine only: on
any other (a second stack beside the first, a rehearsal under another name, a host that still has an old stack) the script talks to the wrong container or to
none, and an integration suite that passes in CI under the default name fails there. Plug and play means the names are never written out: the compose files
interpolate ${COMPOSE_PROJECT_NAME}, and tools and tests find what they need by the labels compose puts on everything (tools/compose-names.sh, tests/integration/test_stack.py).

The names to look for are read from the compose files themselves (every service, network and volume key), so a new service is covered the day it is added.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "deploy" / "compose"

# what is scanned: the code and the tests, not the prose (docs show commands for the default project) and not this file
SCANNED_SUFFIXES = {".py", ".sh", ".yml", ".yaml", ".toml", ".conf", ".env", ".service", ".timer", ".js", ".mjs"}
SKIPPED_PREFIXES = ("docs/", "ui/theme/", "ui/assets/")

# a name that looks like a compose name and is not one: the instancer's built-in fallback for a router it was not told about (compose always tells it)
ALLOWED = {
    ("services/instancer/main.py", "l3mon-router-1"),
}


def top_level_keys(text: str, section: str) -> set[str]:
    """The keys directly under a top-level section (`services:`, `networks:`, `volumes:`) of a compose file, without a YAML parser (CI installs only pytest)."""
    keys: set[str] = set()
    inside = False
    for line in text.splitlines():
        if re.match(r"^[A-Za-z_][\w-]*:", line):
            inside = line.startswith(section + ":")
            continue
        m = inside and re.match(r"^  ([A-Za-z][\w-]*):", line)
        if m:
            keys.add(m.group(1))
    return keys


def names_in_compose_files() -> tuple[set[str], set[str], set[str]]:
    services: set[str] = set()
    networks: set[str] = set()
    volumes: set[str] = set()
    for f in sorted(COMPOSE.glob("compose*.yml")):
        text = f.read_text(encoding="utf-8")
        services |= top_level_keys(text, "services")
        networks |= top_level_keys(text, "networks")
        volumes |= top_level_keys(text, "volumes")
    return services, networks, volumes


def alternation(names: set[str]) -> str:
    return "|".join(sorted(map(re.escape, names), key=len, reverse=True))


def hardcoded_pattern() -> re.Pattern[str]:
    services, networks, volumes = names_in_compose_files()
    assert {"ctfd", "db", "nginx", "router", "agent"} <= services, services  # the scan itself must have found the compose files
    assert {"edge", "internal"} <= networks and {"dbdata", "uploads"} <= volumes, (networks, volumes)
    # some keys are also the names of our plugins (`story` is a volume and the plugin l3mon_story; `ops` a network and the plugin l3mon_ops): `l3mon_story` alone
    # proves nothing, so those are only looked for where a command names a network or a volume
    plugins = {d.name.removeprefix("l3mon_") for d in (ROOT / "plugins").glob("l3mon_*") if d.is_dir()}
    objects = networks | volumes
    plain, ambiguous = objects - plugins, objects & plugins
    parts = [
        # l3mon-db-1, l3mon-challenge-host-router-1
        rf"\bl3mon(?:-challenge-host)?-(?:{alternation(services)})-\d+\b",
        # l3mon_edge, l3mon_dbdata: the project, then the object
        rf"\bl3mon(?:-challenge-host)?_(?:{alternation(plain)})\b",
        # the project itself, written out: a label filter `compose.project=l3mon`, or `-p l3mon` / `--project-name l3mon`
        r"compose\.project=[\"']?l3mon(?:-challenge-host)?\b",
        r"(?:--project-name|(?<![\w-])-p)[ =][\"']?l3mon(?:-challenge-host)?\b",
    ]
    if ambiguous:
        flags = r"(?:--network[\"']?[ =]|-v[\"']?[ =]|\b(?:network|volume) (?:inspect|connect|disconnect|rm|create)[ \w-]*?[ =])"
        parts.append(rf"{flags}[\"']?l3mon(?:-challenge-host)?_(?:{alternation(ambiguous)})\b")
    return re.compile("|".join(parts))


def tracked_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    me = Path(__file__).resolve().relative_to(ROOT).as_posix()
    files = []
    for rel in filter(None, out.split("\0")):
        if rel == me or rel.startswith(SKIPPED_PREFIXES) or Path(rel).suffix not in SCANNED_SUFFIXES:
            continue
        if (ROOT / rel).is_file():
            files.append(Path(rel))
    return files


def test_no_script_or_test_writes_out_a_compose_name():
    pattern = hardcoded_pattern()
    found = []
    for rel in tracked_files():
        for number, line in enumerate((ROOT / rel).read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            for m in pattern.finditer(line):
                if (rel.as_posix(), m.group(0)) not in ALLOWED:
                    found.append(f"{rel.as_posix()}:{number}: {m.group(0)}")
    assert not found, (
        "these write out a compose container, network or volume name, which is only right under one project name. Find the object by its compose labels "
        "(tools/compose-names.sh in a shell script, test_stack.container_name / network_name / volume_names in a test, a ${COMPOSE_PROJECT_NAME} interpolation in a "
        "compose file):\n  " + "\n  ".join(found)
    )


def test_the_scan_catches_what_it_is_for():
    """The pattern is not vacuous: the names that used to be written out are the ones it finds."""
    pattern = hardcoded_pattern()
    for bad in ("l3mon-router-1", "l3mon-instancer-1", "l3mon-challenge-host-agent-1", "l3mon_edge", "l3mon_internal", "l3mon_dbdata", "l3mon_beginner", "l3mon-loki-1"):
        assert pattern.search(f"docker exec {bad} true"), bad
    # a network or a volume that is also the name of a plugin is found where a command names it
    assert pattern.search("docker run --network l3mon_ops alpine") and pattern.search("docker network inspect l3mon_ops")
    assert pattern.search("docker run -v l3mon_story:/var/story alpine")
    assert pattern.search('NETWORK_FLAG=("--network" "l3mon_ops")')
    # the project written out (what tools/ops/preflight.sh used to do)
    assert pattern.search('docker ps --filter "label=com.docker.compose.project=l3mon" --format x')
    assert pattern.search("docker compose -p l3mon ps") and pattern.search("docker compose --project-name l3mon ps")
    for fine in ("l3mon-certificates-1", "l3mon_story", "l3mon_core", "l3mon_ops", "plugins/l3mon_ops/x.py", "CTFd.plugins.l3mon_story", "l3mon-fixture/demo-web:dev",
                 "l3mon_inst_abc", "l3mon-prodedge", "COMPOSE_PROJECT_NAME-router-1",
                 "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME:-l3mon}", "label=com.docker.compose.project=$PROJECT", "docker compose -p $name ps",
                 "pip install -p l3mon_ops"):
        assert not pattern.search(f"x {fine} y"), fine
