# L3m0nCTF platform

The platform and infrastructure behind **L3m0nCTF**, the flagship Capture-The-Flag event of Amrita Vishwa Vidyapeetham, Coimbatore Campus, hosted by TIFAC-CORE in Cyber Security.

It is the official CTFd 3.8.8, hardened, extended by plugins and a theme only (CTFd's own code is untouched), and surrounded by everything a 24-hour event with several hundred players needs: per-team challenge instances with per-team flags, monitoring, backups, a crew control room and a certificate verification portal. Clone it, give it its settings and secrets, and it runs.

## What is in the box

| Part | What it does |
|---|---|
| `docker/ctfd` | The platform image: official CTFd 3.8.8, upgraded libraries, our plugins and theme. Built and scanned in CI. |
| `plugins/` | Twelve CTFd plugins: the broadcast-style board and Guide (`l3mon_board`), release control for channels and programmes (`l3mon_release`), scoring with revoke, restore and bonus (`l3mon_scoring`), per-team instances and dynamic flags (`l3mon_instances`), anti-abuse (`l3mon_guard`), sign-in with Google and CTFtime (`l3mon_auth`, `l3mon_ctftime`), the story overlay (`l3mon_story`), certificates (`l3mon_certificates`), operations endpoints (`l3mon_ops`), the theme glue (`l3mon_theme`) and the base (`l3mon_core`). |
| `ui/theme` | The platform's look, as one CTFd theme. |
| `services/instancer` | The challenge instancer: starts one container per team on one or many challenge hosts, routes players to it (web and raw TCP), enforces limits, stops it on time. |
| `deploy/` | Docker Compose stack in layers (base, production, instancer, operations, identity, verify, beginner), nginx, MariaDB and Redis settings, Prometheus, Alertmanager, Grafana, Loki and Promtail, the challenge-host bootstrap. |
| `tools/` | `python -m l3mon`: settings and secrets, the repository hygiene scanner, the pre-flight check, the rehearsal switch, certificates; shell tools for backup and restore, pulling backups to a laptop, state export and import, the crew gate, maintenance mode and image checks. |
| `config/` | Public examples of the event settings, the instancer's hosts and challenges, and the backup recipients. |
| `tests/` | Integration tests of the running stack, the restore drill, load and browser checks. |
| `docs/` | The runbooks the crew uses during an event, the deployment guides, the security notes. |

## Quick start: the standalone finals release

The standalone finals release uses MariaDB and Redis. Organisers manage teams and participants in CTFd's admin pages. You need Docker with Compose v2, Python and Git.

```bash
git clone https://github.com/L3m0n-CTF/L3m0nCTF.git && cd L3m0nCTF
(cd tools && python -m l3mon secrets generate --dir ../.secrets --only-missing)
docker compose up -d --build
```

Open <http://127.0.0.1:8000>. [docs/deploy/quickstart.md](docs/deploy/quickstart.md) has the organiser's password, an automatic check (`python tools/quickstart_check.py`), the steps by hand and what this mode is not.

## Quick start: the whole stack (on your own computer)

The production stack in development form (MariaDB, Redis, nginx, the instancer on request). You need Docker with Compose v2, Python 3.11 or newer and Git. On Windows use Git Bash.

```bash
git clone https://github.com/L3m0n-CTF/L3m0nCTF.git && cd L3m0nCTF
(cd tools && python -m l3mon secrets generate --dir ../.secrets \
  && python -m l3mon config render ../config/event.example.toml --out ../deploy/compose/generated)
docker build -f docker/ctfd/Dockerfile -t l3mon/ctfd:dev .
tools/compose.sh up -d --wait
```

Open <http://localhost:8080/>. [docs/deploy/local.md](docs/deploy/local.md) explains each step, the day-to-day commands and every check.

## Documentation

- **Running an event:** the [runbooks](docs/runbooks) are numbered by situation: event start, app down, database recovery, scoreboard freeze, instance purge, secret rotation, rollback, maintenance, rehearsal, the activity log, the crew gate, the verification portal and more. [Runbook 14](docs/runbooks/14-who-to-call.md) is the escalation directory.
- **Deploying:** [platform-deployment.md](docs/deploy/platform-deployment.md) (a single host behind Cloudflare), [instancer.md](docs/deploy/instancer.md) and [challenge-host/README.md](deploy/challenge-host/README.md) (challenge hosts), [operations.md](docs/deploy/operations.md) (monitoring and backups), [identity.md](docs/deploy/identity.md), [production-checklist.md](docs/deploy/production-checklist.md).
- **Challenge authors:** [docs/authors](docs/authors) explains how to turn a challenge into an image and put it on air.
- **Security:** [dependency upgrades and the advisories that remain](docs/security/dependency-bumps.md) and the [instancer threat model](docs/security/instancer-threat-model.md).

## Checks

```bash
(cd tools && PYTHONPATH=.. python -m pytest tests -q)        # tool tests, no Docker needed
python -m pytest services/instancer/tests -q               # instancer tests
tools/run-ctfd-tests.sh l3mon/ctfd:dev -- -q /l3mon_tests  # plugin tests, inside the image
(cd tools && python -m l3mon hygiene --root .. --history)  # no flags, secrets or dumps in the files or the history
```

CI runs all of these, scans the image and the pinned third-party images, and runs the integration tests and the restore drill against a real stack (`.github/workflows/ci.yml`).

## Conventions

- This repository is public. It never contains flags, challenge sources or solutions, secrets, database dumps or unreleased material; the hygiene scanner checks that on every change. Those live in a private repository.
- Secrets are generated per machine (`python -m l3mon secrets generate`) and kept in `.secrets/`, which is ignored. Nothing in the repository is a working credential.
- Every change goes through a pull request into `pre-deployment`, the default branch. Release tags are cut from it after the checks pass.
