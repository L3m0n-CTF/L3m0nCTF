# Finals layer: running the platform on servers you cannot experiment on

The rest of this repository assumes a cloud host you can rebuild at will. The **offline finals** run on a closed network, on virtual machines
that the host institution owns, behind firewalls the crew does not control, and usually with one person typing commands by hand. This
folder is the layer for that situation: every step is a script you run once, checks itself, and says plainly what it did.

The plan these scripts serve is six virtual machines on five physical servers:

| Role | What runs there |
|---|---|
| S1 website | The platform (scoreboard, CTFd, database, cache), the reverse proxy, the internal name server |
| S2 standby | A copy of S1, ready to take over |
| S3 front and watch | The load balancer for the challenge ports, logging, monitoring |
| S4 challenges | Every regular challenge |
| S5 challenges (copy) | The same images as S4, for capacity and failover |
| S6 heavy challenges | The challenges that need a lot of memory (blockchain and the like) |

What the platform needs from the network, in a form that can be sent to the campus network team and ticked off: [network-requirements.md](network-requirements.md).

## What exists today

| Piece | Where | State |
|---|---|---|
| **Survey**: a read-only report of one server (system, size, disks, clock, network, Docker, firewall, ports, reachability) | `finals/survey.sh` | Built and tested |
| **Settings**: the networks, the six server addresses and the ports, checked for mistakes | `finals/finals.env.example`, `python -m l3mon finals check` | Built and tested |
| **Offline bundle**: every image in one folder, checksummed, loaded and verified on each server | `finals/bundle/make-bundle.sh`, `finals/bundle/load-bundle.sh` | Built and tested (round trip with a real image, loaded and run with no network) |
| **Firewall**: one set of rules per server, default deny in and out, loaded with a safety timer | `python -m l3mon finals firewall`, `finals/firewall.sh` | Built and tested (nft accepts all six; load, self-revert and confirm tested with real rules) |
| **Network matrix**: what each source must and must not reach, probed from the machine itself | `python -m l3mon finals matrix`, `finals/network-check.sh` | Built and tested |

The next pieces ( the role installers, replication and failover for S1/S2) are planned in the order
they are needed; this page grows as each one is added.

## Step 0: survey every server before anything else

Access to the servers is gated, so find out what is really there before installing anything. The survey installs nothing, changes nothing and
writes one file, its own report (readable by you only). It holds no passwords, keys or environment variables. It does list addresses, ports and
container names, so send it to the crew only.

Copy `finals/survey.sh` to the server (by `scp`, a USB stick or by pasting it into a file), then run it on each of the six machines:

```bash
sudo bash survey.sh                       # root rights add the firewall rules and the program behind each open port
sudo bash survey.sh --peer 10.0.2.11:443  # also test whether that address accepts a connection (as many --peer as you like)
bash survey.sh --no-probe                 # do not test the internet; only the peers you name are contacted
```

It prints the report on the screen and saves it as `l3mon-survey-<hostname>-<time>.txt` in the current folder (`--out FILE` chooses another
place). The report is always a new file: the survey refuses a path that already exists and never follows a link, because it is usually run as
root. Send the file back, or paste the screen; the last block, `== SUMMARY ==`, is one `key: value` line per fact.

What the crew reads from it:

- **vcpu, ram_mb, root_free_gb, docker_data_free_gb**: whether the machine matches the plan (S1/S2 8 vCPU 16 GB; S3 16 vCPU 16 GB; S4/S5 16 vCPU 32 GB; S6 16 vCPU 64 GB).
- **docker, compose, python3, git**: what must be brought in on the offline bundle and what is already there.
- **clock_synced**: a clock that drifts breaks logs, flag timing and instance expiry; fix it before the event.
- **addresses, default_gateway**: the real subnets for the firewall rules.
- **ports_3000_3999_in_use**: anything already listening in the participant port range (the monitoring tools use 3000 and 3100 by default).
- **sudo_without_password, running_as_root**: how much the installers can do without asking.
- **internet**: whether the machine can pull anything at all (on the finals network it should say no).

The survey is covered by `tools/tests/test_finals_survey.py`, which checks that the script contains nothing that changes a machine, never prints
the environment, and produces every section and every summary line on a real Linux system.

## Step 1: write the settings, then build each server's firewall

Copy `finals/finals.env.example` to `finals/finals.env` and put the real values in (the networks and the admin range from ICTS, the six server
addresses, the ports). The file is read as plain text, never run. Then:

```bash
cd tools && python -m l3mon finals check ../finals/finals.env       # lists every mistake; refuses example values until CONFIRMED_WITH_ICTS=yes
```

The check catches overlapping networks, a server outside VLAN 1, two servers with one address, an admin range of `0.0.0.0/0`, and any monitoring port
inside the participants' range (the usual Grafana port 3000 and Loki port 3100 are inside 3000-3999). The firewall of one server is built from the same file:

```bash
sudo bash finals/firewall.sh show    --config finals/finals.env --role s3   # print the rules; change nothing
sudo bash finals/firewall.sh check   --config finals/finals.env --role s3   # nft checks them; nothing is loaded
sudo bash finals/firewall.sh apply   --config finals/finals.env --role s3   # load them; they remove themselves after 90 seconds
sudo bash finals/firewall.sh confirm --role s3                              # from a NEW SSH session that still works: keep them, also after a reboot
sudo bash finals/firewall.sh revert                                         # remove them now
```

The rules sit in their own table, `inet l3mon_finals`; nothing is flushed, so Docker's rules keep working. Everything is dropped unless allowed, in
both directions. Participants (VLAN 2 and 3) reach HTTPS on S1/S2 and the 3000-3999 range on S3 only; the challenge hosts accept that range from S3 only;
SSH comes from the admin range only; the database port is open to the other website server only; outbound is replies, the time server, logs to S3
and the named peers. Docker's published ports are matched by their original destination in the forward hook, because they are rewritten before the
input hook sees them.

Run `apply` on a server only when a second way in exists (a console, or a second SSH session that you open before the timer ends). The timer is the
net, not the plan.

### The load balancer (S3): one port, one instance

Participants may reach exactly one address for instances: **S3, ports 3000-3999**. Every challenge instance gets its own port in that range, and S3 passes
the connection on to the challenge host that owns the port. The range is cut into one slice per host (default 40 % S4, 40 % S5, 20 % S6, so 3000-3399,
3400-3799, 3800-3999); set `S4_PORTS`, `S5_PORTS` and `S6_PORTS` in `finals.env` to choose other slices (all three, inside the range, no overlap). S3's
firewall then rewrites the destination to the owning host and the source to S3's own address, so a challenge host only ever sees S3, and a participant
never learns, or can reach, the address of a challenge host. `apply` on S3 refuses while IP forwarding is off, and tells you the two commands to turn it on.

Each challenge host must serve exactly its slice. In `challenge-host.env` of S4, for the default slices:

```
TCP_PORT_FIRST=3000
TCP_PORT_LAST=3399
```

and in the platform's `hosts.json` every challenge host keeps its own `url` and `router_url` but gets **S3's address** as `public_tcp_host`, because that is
the address participants connect to. A web challenge is then declared with `protocol = "tcp"` in the challenge manifest, so that its instance is handed out
as `S3 address : port` and opened in a browser as `http://S3-address:port/`. (Naming instances with a wildcard campus name instead is possible, but needs a
wildcard record from ICTS and a port in the range for the router; see the open points in `network-requirements.md`.)

`tools/tests/test_finals_forwarding.py` proves this with four network namespaces (a participant, S3, S4 and S5), each loaded with the rules this tool
renders: a connection to a port of S4's slice reaches S4 and S4 sees S3 as the sender, a port of S5's slice reaches S5, nothing else on S3 answers a
participant, and a participant cannot reach S4 directly.

## Step 2: prove the network does what the plan says

The plan is a list of who may reach what. Once the firewalls are on (ICTS's and ours), prove it from both sides instead of trusting it. The matrix is
made from the same settings as the firewall, so the two cannot drift apart: for one source it lists every address and port worth probing and whether
packets must get `through` or must be `blocked`.

```bash
cd tools && python -m l3mon finals matrix ../finals/finals.env --from s4 > ../finals/matrix-s4.txt     # on the crew laptop; also s1..s6, participant2, participant3
bash finals/network-check.sh --matrix finals/matrix-s4.txt                                              # on server S4 (needs only bash)
bash finals/network-check.sh --matrix finals/matrix-participant2.txt --only-failures                    # on a laptop plugged into a VLAN 2 port
```

Every line prints `PASS` or `FAIL`; the last line says how many probes failed and the exit status is 1 if any did. "Through" means a connection is
accepted or refused (the packets arrived); "blocked" means nothing answered within the timeout, which is what a dropping firewall does. Run it from
every server and from one laptop in each participant VLAN before the event, and again after any change to either firewall. A `FAIL ... expected blocked
got through` is a hole; a `FAIL ... expected through got blocked` is something participants or servers will notice.

The standby server S2 serves participants only after it has taken over: set `STANDBY_SERVES=yes` in `finals.env` and re-apply S2's firewall at that moment.

## Step 3: carry the images (the servers have no internet)

On the crew laptop (Docker, internet): build the three images made from this repository once, then collect everything.

```bash
tools/compose.sh build                                                      # l3mon/ctfd, l3mon/instancer and l3mon/instance-router
bash finals/bundle/make-bundle.sh --out finals-bundle                       # these and every third-party image pinned by digest in deploy/compose
bash finals/bundle/make-bundle.sh --out finals-bundle --extra REF --extra REF2   # challenge images (pinned by digest) are added with --extra
```

Copy the folder `finals-bundle` to each server (USB stick, `scp`) and run, inside it:

```bash
bash load-bundle.sh
```

It checks the checksums first (and loads nothing if they differ), loads the images and prints `PASS` or `FAIL` for every reference, looked up exactly as
compose and the instancer ask for it (`name@sha256:...`). The stack and the instancer pin images by digest, and a plain `docker save` / `docker load` keeps that
identity only when the server's Docker uses the **containerd image store**. The survey tells you (`docker_image_store:`); if it says `classic`, switch it on before
loading: in `/etc/docker/daemon.json` put `{ "features": { "containerd-snapshotter": true } }` and restart Docker (new Docker releases already default to it).
