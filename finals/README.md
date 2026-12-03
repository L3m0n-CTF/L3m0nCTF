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

## What exists today

| Piece | Where | State |
|---|---|---|
| **Survey**: a read-only report of one server (system, size, disks, clock, network, Docker, firewall, ports, reachability) | `finals/survey.sh` | Built and tested |
| **Settings**: the networks, the six server addresses and the ports, checked for mistakes | `finals/finals.env.example`, `python -m l3mon finals check` | Built and tested |
| **Firewall**: one set of rules per server, default deny in and out, loaded with a safety timer | `python -m l3mon finals firewall`, `finals/firewall.sh` | Built and tested (nft accepts all six; load, self-revert and confirm tested with real rules) |

The next pieces (the network matrix check, the offline bundle, the role installers, replication and failover for S1/S2) are planned in the order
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
