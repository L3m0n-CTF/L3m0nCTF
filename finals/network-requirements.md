# What the platform needs from the network (the list to agree with ICTS)

This page is the plain list of what the L3m0nCTF platform needs from a campus network and from the six servers. It is written to be sent, read and
ticked off. Every flow below is what `finals/finals.env` and `python -m l3mon finals firewall` implement, so the host firewalls and this page say the same.

## 1. The six servers

| Server | Role | vCPU | RAM | Disk | Network |
|---|---|---|---|---|---|
| S1 | Website: platform (CTFd), database, cache, reverse proxy, internal name server | 8 | 16 GB | 200 GB | VLAN 1 |
| S2 | Standby for S1, same size, takes over on failure | 8 | 16 GB | 200 GB | VLAN 1 |
| S3 | Load balancer for the participants' challenge ports, logging, monitoring | 16 | 16 GB | 400 GB | VLAN 1 |
| S4 | All regular challenges | 16 | 32 GB | 400 GB | VLAN 1 |
| S5 | Copy of S4 (the same images) for capacity and failover | 16 | 32 GB | 400 GB | VLAN 1 |
| S6 | Heavy challenges (blockchain and the like) | 16 | 64 GB | 400 GB | VLAN 1 |

Linux with a recent kernel (nftables) and Docker with Compose v2. Run `finals/survey.sh` on each machine to check this against what is really there.

## 2. What ICTS provides

1. **Three networks**: VLAN 1 (servers), VLAN 2 and VLAN 3 (participants). Their subnets go into `VLAN1_SUBNET`, `VLAN2_SUBNET`, `VLAN3_SUBNET`.
2. **Isolation**: VLAN 2 and VLAN 3 cannot reach each other, and devices inside one participant VLAN cannot reach each other (client isolation).
3. **One administrator range** that may open SSH sessions to the servers (`ADMIN_SSH_RANGE`). Every other source is refused at the host.
4. **Participant access** to exactly two things: **TCP 443 on S1** and **TCP 3000-3999 on S3**. Nothing else on VLAN 1, and no direct route to S2, S4, S5 or S6.
5. **Internet policy** between participants and the internet is ICTS's: the AI-tool blocklist, VPN and tunnel blocking, intrusion detection. The platform does not depend on any of it.
6. **A time server** reachable from VLAN 1 by UDP 123 (`NTP_SERVER`, an IP address). Flags, instance expiry and the logs all depend on a common clock.
7. **Logs for 24 hours of the event**: firewall and traffic logs, and DHCP leases (the mapping from a device address to a team is needed to follow up a complaint).
8. **Access for the crew** during the event to the participant VLANs' switch ports (a laptop plugged into a VLAN 2 and a VLAN 3 port) to run `finals/network-check.sh` before the event.
9. **Cloud-hosted challenges**, if any, must stay reachable from the participant VLANs through ICTS's firewall; list their addresses and ports with ICTS.

## 3. The flows between the servers (what the host firewalls allow)

Everything else is dropped, in both directions. Replies to allowed connections are always allowed.

| From | To | Port | Why |
|---|---|---|---|
| VLAN 2, VLAN 3 | S1 | TCP 443 | The website |
| VLAN 2, VLAN 3 | S2 | TCP 443 | Only after the standby has taken over (`STANDBY_SERVES=yes`) |
| VLAN 2, VLAN 3 | S3 | TCP 3000-3999 | Challenge instances, through the load balancer |
| Admin range | all servers | TCP 22 | SSH |
| Admin range | S1, S2 | TCP 443 | The crew's view of the website |
| Admin range | S3 | TCP 8400, 9090 | Dashboards and metrics (`GRAFANA_PORT`, `PROMETHEUS_PORT`) |
| S1 | S2 | TCP 3306 | Database replication |
| S2 | S1 | TCP 3306 | Replication after a failover, in the other direction |
| S1, S2 | S4, S5, S6 | TCP 8300, 8090 | The instancer's agent and router on each challenge host (`AGENT_PORT`, `ROUTER_PORT`) |
| S3 | S4, S5, S6 | TCP 3000-3999 | The load balancer forwards participants' connections; each host serves its own slice of the range, and sees S3 as the sender |
| S3 | S4, S5, S6 | TCP 8300, 8090 | Instance routes and health |
| S3, S4, S5, S6 | S1, S2 | TCP and UDP 53 | Internal names |
| S1, S2, S4, S5, S6 | S3 | UDP/TCP 514, TCP 8100 | Logs (`SYSLOG_PORT`, `LOKI_PORT`) |
| S3 | all other servers | TCP 9100 | Metrics (`NODE_EXPORTER_PORT`) |
| every server | the time server | UDP 123 | Time |

The monitoring tools' usual ports 3000 (Grafana) and 3100 (Loki) lie inside the participants' range, so they are moved out of it (8400 and 8100); `finals check`
refuses any setting that puts a service port inside `LB_PORT_RANGE`.

## 4. Names and certificates

- Participants open one website address that resolves, on the campus name server, to S1. The platform's certificate for it must be one the participants' devices
  trust (a campus certificate authority or a public certificate that was issued before the event; the servers themselves have no internet to fetch one).
- Challenge instances are addressed by **port**: `S3 address : port`, one port per instance, so no wildcard name is needed. A wildcard campus name pointing
  at S3 is the alternative; see the open points below.

## 5. Open points (decisions that change what is built)

1. **How a web challenge instance is addressed** on the participants' side. **Built and tested: a plain port per instance** on S3 (the safer choice: it needs
   nothing from ICTS beyond the range, and it does not depend on a name server being right on the day). Its cost: browsers share cookies across the ports of one
   address, so two web instances open at once in one browser can overwrite each other's session cookie, and the traffic is plain HTTP. The alternative is a
   wildcard campus name that resolves to S3; it would need a wildcard record from ICTS. Say if ICTS can give one and it should be built as well.
2. **Where the instancer's router runs** (S3 beside the load balancer, or on each challenge host as today), which decides whether S3 only forwards bytes or
   also reads the HTTP request.
3. **The two standby moves**: whether failover to S2 is a manual switch (the crew changes the name and sets `STANDBY_SERVES=yes`) or an address that moves.
4. **Log delivery**: a syslog sink on S3 is assumed; if ICTS wants the logs in its own system, name its address and port.
5. **Dates**: when each server is handed over. The survey and the firewall check can be run the moment there is a shell.
