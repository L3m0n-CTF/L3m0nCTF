# Standalone finals release

This release runs **CTFd 3.8.8, MariaDB 10.11 and Redis 7**. MariaDB stores accounts, teams, challenges, submissions and plugin data. Redis handles shared caching and sessions. The organisers create or import event accounts in CTFd.

The [finals handoff](finals-handoff.md) covers challenge hosts, plugin inputs and the 120-team rehearsal. The [full deployment](platform-deployment.md) includes the reverse proxy, HTTPS and operations services.

## You need

- Docker with Compose v2 (Docker Desktop on Windows and macOS). Check with `docker compose version`.
- Git.
- Preloaded image archives for an offline start, or internet access for the first build and pull.
- Python 3.10 or newer to generate secret files and run the automatic checks.

On Windows run the commands in PowerShell. (In Git Bash put `MSYS_NO_PATHCONV=1` in front of any command that has a path starting with `/`, or Git Bash rewrites the path.)

## 1. Start it

```bash
git clone https://github.com/L3m0n-CTF/L3m0nCTF.git
cd L3m0nCTF
(cd tools && python -m l3mon secrets generate --dir ../.secrets --only-missing)
```

Set the organiser password privately in `.secrets/PRESET_ADMIN_PASSWORD` before the first start. Set `ADMIN_NAME` in `.env` only when using a name other than the default `tifac-core-admin`.

```bash
docker compose up -d --build
```

Wait about a minute, then run `docker compose ps`. The status must say **healthy**.

If you received a prebuilt image archive, load the archive for your VM's CPU architecture and start Compose from the checkout.

```bash
docker load -i l3mon-finals-v2-amd64.tar
docker compose -f compose.yaml -f compose.offline.yaml up -d --no-build --pull never --wait
```

For access from other machines, set `L3MON_BIND` in `.env` to the VM's event-network address before starting Compose. The default binds to the VM's loopback address.

## 2. Sign in as the organiser

The default name is `tifac-core-admin`. Read the initial password from the protected file on the platform VM.

```bash
docker compose exec ctfd cat /run/secrets/PRESET_ADMIN_PASSWORD
```

Open <http://127.0.0.1:8000> and sign in as the organiser. Open **Admin Panel** from the Channels menu or go directly to <http://127.0.0.1:8000/admin>.

To choose the event name, organiser name or port, copy `.env.example` to `.env` before the first start. CTFd seeds the organiser on a fresh MariaDB volume. For an existing database, change that account in CTFd.

## 3. What a person sees without an account

The sign-in page has no "Register" and no "Forgot your password?". `/register`, `/reset_password` and `/confirm` answer with one sentence: *Accounts are made by the organisers.* Nothing is created by asking.

## 4. Check it automatically (about a minute)

```bash
python tools/quickstart_check.py
```

It plays an organiser and a participant through the whole thing and prints PASS or FAIL for every step. At the end it must print `ALL STEPS PASSED`. It removes what it made; the audit log keeps its lines.

## 5. Do it by hand

As the organiser, at <http://127.0.0.1:8000/admin>:

1. **Users, then the plus button.** Type a name, **a made-up address such as `asha@event.local`** (CTFd wants one per person; nothing is ever sent to it) and a password. Tick **Verified**. Submit.
2. **Teams, then the plus button.** Type a team name, a made-up address and a password. Submit. Open the team, press the *add members* icon, search for the person, pick them, **Add Users**. The first person added becomes the captain.
3. **Challenges, then the plus button.** Name, category, message, value. Create. In the next window type the flag, leave the state as it is, **Finish**.
4. **Release control** (in the top bar; <http://127.0.0.1:8000/admin/l3mon/release>):
   1. *A channel*: type a name, **Add the channel**.
   2. *A challenge on a channel*: the challenge is already chosen; **Put it on the channel**.
   3. Press **Release now** on the channel, then **Release now** on the programme under it, and confirm. Players see nothing until both are released.

As a participant (use a private window, or sign the organiser out first, because they share the browser's cookies):

1. Sign in at <http://127.0.0.1:8000> with the name and password the organiser typed.
2. The board shows the channel. Open the programme, type the flag, **Send**. A right flag gives the points (TRP).
3. **Scoreboard** shows the team. A team that finishes every programme of a channel gets the channel bonus of 100 TRP.

A participant who has an account but is not in a team is signed out with *Your account is not in a team yet. Ask the organisers.* Put them in a team (step 2).

## Stop, start, erase

| What | Command |
|---|---|
| Stop it, keep everything | `docker compose stop` |
| Start it again | `docker compose start` |
| Remove the container, keep the data | `docker compose down` |
| **Erase everything** (data, password, accounts) | `docker compose down -v` |
| Update after a `git pull` | `docker compose up -d --build` |

## Event data and optional services

- **No dates.** The platform is live from the first minute; there is no start, no end and no freeze. The organisers decide what is on air and when, with Release control.
- **No limits on a team's size.** The organiser adds as many people as they want.
- MariaDB persists in `dbdata`. The `data` volume holds the uploads and session key. To move data from the earlier SQLite rehearsal, use CTFd export and import on a separate copy before populating the finals database.
- Per-team challenge services and story content use [the finals plugin overlay](finals-handoff.md#per-team-instances). Backups, monitoring and HTTPS can be supplied by the full deployment.
- **E-mail:** none is sent, ever. A person's settings page still shows an e-mail field (CTFd's own); it holds the made-up address.
- **Outside links:** the footer's *Website*, *Rules* and *Privacy* lead to the public event website and need the internet.
- This branch builds the local image `l3mon/ctfd:finals-team-files`. See [team file setup](team-files.md) for the roster and package format.
