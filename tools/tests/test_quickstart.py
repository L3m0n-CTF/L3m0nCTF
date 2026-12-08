"""The standalone platform with MariaDB, Redis, and manually managed accounts.

These tests read the files (no Docker needed). The behaviour is tested twice more: the plugin tests (plugins/l3mon_core/tests/test_manual_accounts.py) run
the switch inside CTFd, and the CI job `quickstart` builds the image, starts compose.yaml and runs tools/quickstart_check.py against it.

What they pin:
  * compose.yaml keeps MariaDB and Redis on the backend and publishes only CTFd on loopback by default;
  * every setting compose.yaml reads is explained in .env.example, and nothing else is;
  * the production stack, the finals layer and the tools never switch the quick start or manual accounts on, and the production entry script
    refuses to start when it is asked for both;
  * the event settings the quick start makes have no start, no end and no team size, close sign-up and ask for no e-mail check;
  * the check tool uses the standard library only (a friend runs it with whatever Python he has).
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = (ROOT / "compose.yaml").read_text(encoding="utf-8")
ENV_EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")
BOOTSTRAP = (ROOT / "docker" / "ctfd" / "l3mon-quickstart.sh").read_text(encoding="utf-8")
ENV_SCRIPT = (ROOT / "docker" / "ctfd" / "l3mon-env.sh").read_text(encoding="utf-8")


def test_the_compose_file_starts_ctfd_with_mariadb_and_redis():
    services = re.findall(r"^  ([a-z0-9_-]+):\s*$", COMPOSE.split("\nservices:")[1].split("\nvolumes:")[0], re.M)
    assert services == ["ctfd", "db", "cache"], services
    assert re.search(r"^\s+- data:/data\s*$", COMPOSE, re.M)
    assert "dbdata:/var/lib/mysql" in COMPOSE
    assert "DATABASE_PROTOCOL: mysql+pymysql" in COMPOSE and "DATABASE_HOST: db" in COMPOSE
    assert "REDIS_HOST: cache" in COMPOSE and "internal: true" in COMPOSE
    assert "sqlite://" not in BOOTSTRAP and "Refusing to start" in BOOTSTRAP
    assert 'L3MON_QUICKSTART: "1"' in COMPOSE


RELEASE_IMAGE = "l3mon/ctfd:L3m0n-Pl4tf0rm-v2"


def test_the_release_image_has_one_name_everywhere():
    """Compose, CI and the quick-start page use the same tag."""
    assert re.search(r"^    image: " + re.escape(RELEASE_IMAGE) + r"\s*$", COMPOSE, re.M)
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert RELEASE_IMAGE in ci, "the CI job that starts the image by name must use the release name"
    assert "l3mon/ctfd:quickstart" not in COMPOSE + ci, "the old name must be gone"
    assert RELEASE_IMAGE in (ROOT / "docs" / "deploy" / "quickstart.md").read_text(encoding="utf-8")


def test_the_port_is_on_the_loopback_unless_the_person_says_otherwise():
    assert '"${L3MON_BIND:-127.0.0.1}:${L3MON_PORT:-8000}:8000"' in COMPOSE
    assert "0.0.0.0" not in COMPOSE.replace("L3MON_BIND=0.0.0.0", "")


def test_the_compose_file_reads_secrets_from_private_files():
    for line in COMPOSE.splitlines():
        code = line.split("#", 1)[0]
        assert not re.search(r"(?i)(password|secret|token|key)\s*:\s*[\"']?[A-Za-z0-9]{8,}", code), line
    for name in ("DATABASE_PASSWORD", "DATABASE_ROOT_PASSWORD", "REDIS_PASSWORD", "PRESET_ADMIN_PASSWORD"):
        assert f"{name}: {{file: ./.secrets/{name}}}" in COMPOSE


def test_the_image_is_built_from_the_platform_dockerfile_and_that_file_lets_the_bootstrap_in():
    assert "dockerfile: docker/ctfd/Dockerfile" in COMPOSE
    dockerfile = (ROOT / "docker" / "ctfd" / "Dockerfile").read_text(encoding="utf-8")
    assert "docker/ctfd/l3mon-quickstart.sh /usr/local/lib/l3mon-quickstart.sh" in dockerfile
    assert "mkdir -p /data && chown 1001:1001 /data" in dockerfile, "the volume takes the owner of the folder: the web user must be able to write it"
    allowed = (ROOT / "docker" / "ctfd" / "Dockerfile.dockerignore").read_text(encoding="utf-8")
    assert "!docker/ctfd/l3mon-quickstart.sh" in allowed, "the build context is an allow-list; a file that is not listed is 'not found' in the build"


def test_every_setting_the_compose_file_reads_is_explained_in_the_example_and_nothing_else_is():
    read = set(re.findall(r"\$\{([A-Z0-9_]+)(?::-[^}]*)?\}", COMPOSE))
    explained = set(re.findall(r"^([A-Z0-9_]+)=", ENV_EXAMPLE, re.M))
    assert read == explained, f"compose reads {sorted(read)}, the example explains {sorted(explained)}"


def test_every_default_in_the_example_is_the_default_of_the_compose_file():
    for name, value in re.findall(r"^([A-Z0-9_]+)=(.*)$", ENV_EXAMPLE, re.M):
        match = re.search(r"\$\{" + name + r":-([^}]*)\}", COMPOSE)
        assert match, name
        assert match.group(1) == value, f"{name}: the example says '{value}', the compose file says '{match.group(1)}'"


def test_production_and_the_finals_never_switch_the_quick_start_or_manual_accounts_on():
    offenders = []
    for folder in ("deploy", "finals", "tools/l3mon", "config"):
        base = ROOT / folder
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if path.is_file() and path.suffix in {".yml", ".yaml", ".sh", ".py", ".toml", ".env", ".template", ".conf", ".example"}:
                text = path.read_text(encoding="utf-8", errors="ignore")
                if "L3MON_QUICKSTART" in text or "L3MON_MANUAL_ACCOUNTS" in text:
                    offenders.append(path.relative_to(ROOT).as_posix())
    assert not offenders, offenders


def test_the_entry_script_refuses_the_quick_start_next_to_the_production_files():
    guard = ENV_SCRIPT.index("L3MON_QUICKSTART")
    refuse = ENV_SCRIPT.index("Refusing to start", guard)
    source = ENV_SCRIPT.index("source /usr/local/lib/l3mon-quickstart.sh")
    assert guard < refuse < source, "the refusal must come before the quick start is read"
    section = ENV_SCRIPT[guard:source]
    assert "/run/secrets/SECRET_KEY" in section and "/run/config/preset_configs.json" in section and "exit 1" in section


def test_the_bootstrap_makes_settings_with_no_date_no_team_size_and_no_sign_up():
    preset = BOOTSTRAP.split("PRESET_CONFIGS=", 1)[1]
    keys = set(re.findall(r"'([a-z_]+)':", preset))
    assert not keys & {"start", "end", "freeze", "team_size", "mail_server", "mailfrom_addr"}, keys & {"start", "end", "freeze", "team_size"}
    assert {"registration_visibility", "verify_emails", "user_mode", "ctf_theme"} <= keys
    assert "'registration_visibility': 'private'" in preset
    assert "'verify_emails': False" in preset
    assert "'user_mode': 'teams'" in preset
    assert "L3MON_MANUAL_ACCOUNTS=1" in BOOTSTRAP


def test_the_bootstrap_keeps_what_it_makes_in_files_only_the_owner_can_read_and_never_prints_the_password():
    assert "umask 077" in BOOTSTRAP and "chmod 700" in BOOTSTRAP
    assert "secrets.token_hex(32)" in BOOTSTRAP
    assert not re.search(r"echo[^\n]*\$\{?PRESET_ADMIN_PASSWORD|echo[^\n]*\$\(<[^)]*admin_password", BOOTSTRAP), "the password is read from the volume, not written to the log"


def test_the_scripts_are_plain_text_with_unix_line_ends():
    for name in ("l3mon-quickstart.sh", "l3mon-env.sh"):
        raw = (ROOT / "docker" / "ctfd" / name).read_bytes()
        assert b"\r" not in raw, f"{name}: a carriage return breaks bash inside the image"
        raw.decode("ascii")


def test_the_check_tool_uses_the_standard_library_only():
    tree = ast.parse((ROOT / "tools" / "quickstart_check.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported <= set(sys.stdlib_module_names), imported - set(sys.stdlib_module_names)


def test_the_quick_start_page_names_the_commands_that_exist():
    page = (ROOT / "docs" / "deploy" / "quickstart.md").read_text(encoding="utf-8")
    assert "docker compose up -d --build" in page
    assert "docker compose exec ctfd cat /run/secrets/PRESET_ADMIN_PASSWORD" in page
    assert "python tools/quickstart_check.py" in page and (ROOT / "tools" / "quickstart_check.py").is_file()
    assert "docker compose down -v" in page
    assert "docs/deploy/quickstart.md" in (ROOT / "README.md").read_text(encoding="utf-8")
