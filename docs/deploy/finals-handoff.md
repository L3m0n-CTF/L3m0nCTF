# Finals handoff

## Platform VM

For personalized static downloads, check out `codex/finals-team-files` and build the platform from source. Follow [team file setup](team-files.md) for the upgrade, roster and publication steps. The older V2 archive contains the previous application. For a new installation, first generate deployment secrets and set the organizer password as described in the [standalone quick start](quickstart.md).

Set `L3MON_BIND` to the event-facing IP and `L3MON_PORT` to the desired port. If a campus reverse proxy terminates HTTPS, bind the backend where that proxy can reach it. MariaDB and Redis stay on the internal Compose network. Keep the MariaDB `dbdata` and platform `data` volumes when replacing the application container.

Sign in as `tifac-core-admin`, open **Admin Panel**, and create or import the authorised teams, users and challenges. Assign a user to each team and release both its channel and programme before attempting a flag. Take a [backup](../runbooks/03-database-recovery.md) before importing real event data, and use a separate database for rehearsals.

## Per-team instances

CTFd receives a start request, checks the programme and team, computes a team-specific flag, then asks a challenge host to run the programme's image. The host agent starts a container and the router delivers its HTTP or TCP service. CTFd checks the submitted flag and records the solve in MariaDB. The platform VM holds the flag secret and the agents receive individual flags for each start.

1. On the challenge VMs, start the agent, router and socket proxy using [the challenge-host Compose file](../../deploy/compose/compose.challenge-host.yml) and the [challenge-host guide](../../deploy/challenge-host/README.md). Preload the approved challenge images and match each programme slug to the `slug` in the [challenge manifest](../../config/instancer/challenges.example.toml). The manifest records the image, protocol, port, limits and lifetime.
2. On the platform VM, copy and edit the [hosts example](../../config/instancer/hosts.example.json). Use each agent's campus address in `url`. Set `L3MON_HOSTS_FILE` to the resulting file and `L3MON_INSTANCER_TOKENS_DIR` to a directory with one `INSTANCER_TOKEN_<NAME>` file per host. Match each token to that host's agent token. Keep these files inside the private deployment directory and ensure CTFd's container user can read the mounted files. The Compose overlay reads `FLAG_HMAC_SECRET` from `.secrets/`.
3. Set the same `INSTANCE_DOMAIN` across the challenge hosts and routing layer. Route wildcard HTTP instance names to the router and route TCP connections to the challenge host and port shown by CTFd. On an isolated campus network, supply equivalent DNS and TLS through campus infrastructure. The [fleet routing guide](instancer.md#4-multi-host-fleet-management-hostsjson) describes the central-router option. Keep the agent API on the management network and let players reach the router or relay.
4. Start the platform with the overlay. Set `L3MON_STORY_DIR` to the compiled story folder if testing story content.

```bash
docker compose -f compose.yaml -f compose.offline.yaml -f compose.finals-plugins.yaml up -d --no-build --pull never --wait
```

5. In rehearsal, create a programme with delivery `live_single` and a `l3mon_dynamic` flag. Release its channel and programme. Use the [harmless web fixture](../../services/instancer/tests/fixtures/web/) as the first image. Sign in as two rehearsal teams and start an instance for each. Confirm the returned addresses are distinct and reachable from the event network, a repeated start returns the existing instance, the fixture flag scores for its own team, and **Stop instance** removes the route. Repeat for a TCP fixture and expiry before loading the finals challenge catalogue. The [player API](../../plugins/l3mon_instances/api.py), [flag validator](../../plugins/l3mon_instances/flag.py), [agent](../../services/instancer/main.py) and [router](../../services/instancer/router/) are the relevant code.

For a loopback rehearsal, [the automated fixture check](../../tools/finals_instance_check.py) creates the programme and teams, exercises start, routing, flag submission and stop, and checks that each route disappears. Pass `--url` and `--router` for the local platform and router ports. The fixture programme slug is `demo-web`, as defined in the example manifest.

## Plugin rehearsal

| Plugin | What to configure or check |
| --- | --- |
| Core, theme and board (`l3mon_core`, `l3mon_theme`, `l3mon_board`) | Sign in, open the Guide, follow a programme, and confirm the organizer-only Admin Panel link and activity log. |
| Release and scoring (`l3mon_release`, `l3mon_scoring`) | Release a fixture channel and programme, submit a correct flag, and check standings and submissions. |
| Instance management (`l3mon_instances`) | Run the two-team lifecycle above with a challenge host, router and secret files. |
| Anti-abuse (`l3mon_guard`) | Open the crew evidence page and verify test evidence visibility. Turnstile requires site configuration and outbound access and can be exercised in the identity-enabled deployment. |
| Google and CTFtime (`l3mon_auth`, `l3mon_ctftime`) | Manual accounts are enabled in the standalone profile. For OAuth callback tests, use the [full deployment](platform-deployment.md) with `L3MON_IMAGE_TAG=L3m0n-Pl4tf0rm-v2`, the [identity overlay](../../deploy/compose/compose.identity.yml) and [CTFtime configuration](../ctftime-endpoints.md) on a separate provider-connected staging host. Standings feeds can be checked locally without OAuth. |
| Stories (`l3mon_story`) | Mount compiled story content, release the linked channel and open the cold open from a player account. |
| Certificates (`l3mon_certificates`) | Import a test code mapped to an existing player via [the loader](../../plugins/l3mon_certificates/loader.py), release it and check the card and verification URL. Use the [verification overlay](../../deploy/compose/compose.verify.yml) to host the portal. |
| Operations (`l3mon_ops`) | Read `/readyz` and `/l3mon/metrics`. Use the [operations overlay](../../deploy/compose/compose.ops.yml) for alerting and dashboards. |

## 120-team rehearsal

Use a distinct Compose project and an empty MariaDB volume. Bind the rehearsal to loopback. The following commands use the default `tifac-core-admin` account and the local organiser secret file. The load check provisions one signed-in player per team, then runs account-level traffic, wrong and correct submissions, and verifies that every team scores. It leaves synthetic data in the rehearsal database for inspection.

```bash
L3MON_PORT=18142 docker compose -p l3mon-finals-load -f compose.yaml -f compose.offline.yaml up -d --no-build --pull never --wait
COMPOSE_PROJECT_NAME=l3mon-finals-load python tools/quickstart_check.py --url http://127.0.0.1:18142
python tools/finals_load_check.py --url http://127.0.0.1:18142 --teams 120
```

The rehearsal runs the platform workload. Repeat it with the campus proxy and separately exercise simultaneous instance starts on the challenge fleet to measure that deployment's capacity.
