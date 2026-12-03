#!/usr/bin/env bash
# finals/survey.sh: a read-only survey of one server, for the L3m0nCTF offline finals.
#
# Access to the finals servers is gated, so the first thing the team needs from each machine is a plain report of what
# is really there: system, size, disks, clock, network, installed software, Docker, firewall, open ports, kernel
# settings and what the machine can reach. This script collects that and changes nothing: it installs nothing, writes
# no setting, starts and stops nothing, and writes exactly one file, its own report (mode 600).
#
# The report holds no passwords, keys or environment variables. It does list addresses, ports and container names, so
# send it to the team only.
#
# Run it on each server and send the report file (or paste the screen) back:
#     bash finals/survey.sh                         # as a normal user: a good part of the report
#     sudo bash finals/survey.sh                    # as root: also the firewall rules and the programs behind each port
#     bash finals/survey.sh --peer 10.0.0.12:443    # also test whether that address accepts a connection
#
# The last block of the report ("== SUMMARY ==") is one "key: value" line per fact, easy to read by eye or to parse.
set -u
export LC_ALL=C

SURVEY_VERSION=1
MAXLINES=120
OUT=""
PROBE=1
PEERS=()

usage() {
  cat <<'EOF'
usage: survey.sh [--out FILE] [--peer HOST:PORT]... [--no-probe]

Reads the state of this server and writes a text report. It changes nothing.

  --out FILE        where to save the report (default: ./l3mon-survey-<hostname>-<time>.txt, readable by you only)
  --peer HOST:PORT  also test whether this address accepts a TCP connection (can be given several times)
  --no-probe        do not test the internet; only the peers you name are contacted
  -h, --help        this text

Run it with root rights to also read the firewall rules and the names of the programs behind each open port.
The report holds no passwords, keys or environment variables. It does list addresses, ports and container names,
so share it only with the team.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --out)
      [ $# -ge 2 ] || { echo "survey.sh: --out needs a file name" >&2; usage >&2; exit 2; }
      OUT="$2"; shift 2 ;;
    --peer)
      [ $# -ge 2 ] || { echo "survey.sh: --peer needs HOST:PORT" >&2; usage >&2; exit 2; }
      case "$2" in
        *[!A-Za-z0-9._:-]*|"")
          echo "survey.sh: not a HOST:PORT address: $2" >&2; usage >&2; exit 2 ;;
      esac
      case "$2" in
        *:*[!0-9]*|*:) echo "survey.sh: not a HOST:PORT address: $2" >&2; usage >&2; exit 2 ;;
        *:*) ;;
        *) echo "survey.sh: not a HOST:PORT address: $2" >&2; usage >&2; exit 2 ;;
      esac
      PEERS+=("$2"); shift 2 ;;
    --no-probe) PROBE=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "survey.sh: unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

have() { command -v "$1" >/dev/null 2>&1; }

IS_ROOT=0
[ "$(id -u 2>/dev/null || echo 1)" = "0" ] && IS_ROOT=1

HOST="$(uname -n 2>/dev/null || echo unknown)"
NOW_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || echo unknown)"

# The report file: always a NEW file, private to the user (mode 600), because it names addresses and ports. This script is
# usually run as root, so it never overwrites an existing file and never follows a link: a path that already exists (or is a
# link, even a dangling one) is refused, and the file is opened once, with noclobber, so that nothing can be swapped in.
if [ -z "$OUT" ]; then
  OUT="./l3mon-survey-${HOST}-$(date -u '+%Y%m%d-%H%M%S' 2>/dev/null || echo now).txt"
fi
if [ -e "$OUT" ] || [ -L "$OUT" ]; then
  echo "survey.sh: $OUT already exists; choose another name with --out (the survey never overwrites a file)" >&2
  exit 1
fi
umask 077
set -C
if ! { exec 9>"$OUT"; } 2>/dev/null; then
  echo "survey.sh: cannot create $OUT here; choose another place with --out" >&2
  exit 1
fi
set +C
# noclobber lets bash open an existing device behind a link without creating it; the report must be a regular file.
if [ ! -f /dev/fd/9 ]; then
  echo "survey.sh: $OUT is not a plain file; choose another name with --out" >&2
  exit 1
fi

section() { printf '\n== %s ==\n' "$1"; }
kv() { printf '%s: %s\n' "$1" "$2"; }

# show PROGRAM ARGS...: print the command line, then its output (bounded), or say the program is missing.
show() {
  if have "$1"; then
    printf '$ %s\n' "$*"
    timeout 20 "$@" 2>&1 | head -n "$MAXLINES"
  else
    printf '(%s is not installed)\n' "$1"
  fi
}

# probe_tcp HOST PORT: one TCP connection attempt with a 3-second limit; prints how it went.
probe_tcp() {
  local rc
  timeout 3 bash -c 'exec 3<>"/dev/tcp/$0/$1"' "$1" "$2" 2>/dev/null
  rc=$?
  case "$rc" in
    0) echo "open" ;;
    124) echo "blocked (no answer in 3 s)" ;;
    *) echo "closed (refused or unreachable)" ;;
  esac
}

# ---------------------------------------------------------------------------------------------------------------
# Facts: collected once, printed in the sections and again in the summary.
# ---------------------------------------------------------------------------------------------------------------
collect() {
  F_os="$(grep -m1 '^PRETTY_NAME=' /etc/os-release 2>/dev/null | cut -d= -f2- | tr -d '"')"
  [ -n "$F_os" ] || F_os="unknown"
  F_kernel="$(uname -r 2>/dev/null || echo unknown)"
  F_arch="$(uname -m 2>/dev/null || echo unknown)"
  F_virt="$(have systemd-detect-virt && systemd-detect-virt 2>/dev/null || true)"
  [ -n "$F_virt" ] || F_virt="unknown"

  F_vcpu="$(nproc 2>/dev/null || grep -c '^processor' /proc/cpuinfo 2>/dev/null || echo unknown)"
  F_ram_mb="$(awk '/^MemTotal:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null)"
  [ -n "$F_ram_mb" ] || F_ram_mb="unknown"
  F_swap_mb="$(awk '/^SwapTotal:/ {printf "%d", $2/1024}' /proc/meminfo 2>/dev/null)"
  [ -n "$F_swap_mb" ] || F_swap_mb="unknown"
  F_root_free_gb="$(df -Pk / 2>/dev/null | awk 'NR==2 {printf "%d", $4/1048576}')"
  [ -n "$F_root_free_gb" ] || F_root_free_gb="unknown"

  F_docker="not installed"
  F_docker_root=""
  if have docker; then
    F_docker="$(timeout 15 docker version --format '{{.Server.Version}}' 2>/dev/null | head -n 1)"
    if [ -z "$F_docker" ]; then
      v="$(docker --version 2>/dev/null | head -n 1)"
      if [ -n "$v" ]; then
        F_docker="client only ($v); the daemon cannot be reached from this account"
      else
        F_docker="client only; the daemon cannot be reached from this account"
      fi
    else
      F_docker_root="$(timeout 15 docker info --format '{{.DockerRootDir}}' 2>/dev/null | head -n 1)"
    fi
  fi
  F_image_store="unknown"
  if have docker && [ "$F_docker" != "not installed" ] && [ "${F_docker#client only}" = "$F_docker" ]; then
    if timeout 15 docker info --format '{{.DriverStatus}}' 2>/dev/null | grep -q 'io.containerd.snapshotter.v1'; then
      F_image_store="containerd"
    else
      F_image_store="classic (a bundle's images lose their name@sha256 identity here: switch on the containerd image store)"
    fi
  fi
  F_docker_free_gb="unknown"
  if [ -n "$F_docker_root" ] && [ -d "$F_docker_root" ]; then
    F_docker_free_gb="$(df -Pk "$F_docker_root" 2>/dev/null | awk 'NR==2 {printf "%d", $4/1048576}') (in $F_docker_root)"
  fi
  F_compose="not installed"
  if have docker; then
    v="$(timeout 15 docker compose version --short 2>/dev/null | head -n 1)"
    [ -n "$v" ] && F_compose="$v"
  fi
  if [ "$F_compose" = "not installed" ] && have docker-compose; then
    v="$(docker-compose version --short 2>/dev/null | head -n 1)"
    [ -n "$v" ] && F_compose="v1: $v"
  fi

  F_python3="not installed"
  if have python3; then
    F_python3="$(python3 -c 'import sys; v=sys.version_info; print("%d.%d.%d" % v[:3] + ("" if v >= (3, 11) else " (too old: the l3mon tool needs 3.11 or newer)"))' 2>/dev/null)"
    [ -n "$F_python3" ] || F_python3="installed, version unreadable"
  fi
  F_git="not installed"
  if have git; then F_git="$(git --version 2>/dev/null | awk '{print $3}')"; fi

  v=""
  if have timedatectl; then v="$(timedatectl show -p NTPSynchronized --value 2>/dev/null | head -n 1)"; fi
  case "$v" in
    yes) F_clock_synced="yes" ;;
    no) F_clock_synced="no (the clock is not synchronised: logs, flags and instance times need a common clock)" ;;
    *) F_clock_synced="unknown (no timedatectl answer)" ;;
  esac

  F_addresses="$(ip -4 -o addr show scope global 2>/dev/null | awk '{printf "%s%s=%s", sep, $2, $4; sep=" "}')"
  [ -n "$F_addresses" ] || F_addresses="none found"
  F_gateway="$(ip -4 route show default 2>/dev/null | awk 'NR==1 {for (i=1; i<NF; i++) if ($i=="via") {print $(i+1); exit}}')"
  [ -n "$F_gateway" ] || F_gateway="none"

  if [ "$IS_ROOT" = "1" ]; then
    F_sudo="yes (running as root)"
  elif sudo -n true 2>/dev/null; then
    F_sudo="yes"
  else
    F_sudo="no (not allowed to run privileged commands without a password)"
  fi

  F_ports_in_range="$(ss -tuln 2>/dev/null | awk 'NR>1 {n=split($5, a, ":"); p=a[n]+0; if (p>=3000 && p<=3999) print p}' | sort -nu | tr '\n' ' ' | sed 's/ $//')"
  [ -n "$F_ports_in_range" ] || F_ports_in_range="none"
  F_listen_count="$(ss -tuln 2>/dev/null | awk 'NR>1' | wc -l | tr -d ' ')"

  # Reachability: the internet test only when allowed; the peers you named are always tested.
  F_dns="skipped (--no-probe)"
  F_internet="skipped (--no-probe)"
  if [ "$PROBE" = "1" ]; then
    if getent hosts github.com >/dev/null 2>&1; then F_dns="github.com resolves"; else F_dns="github.com does not resolve"; fi
    r="$(probe_tcp 1.1.1.1 443)"
    case "$r" in
      open) F_internet="yes" ;;
      *) F_internet="no (1.1.1.1:443 is $r)" ;;
    esac
  fi
  F_peer_lines=""
  for p in ${PEERS[@]+"${PEERS[@]}"}; do
    r="$(probe_tcp "${p%:*}" "${p##*:}")"
    F_peer_lines="${F_peer_lines}$(printf '%-30s %s' "$p" "$r")"$'\n'
  done
}

# ---------------------------------------------------------------------------------------------------------------
main() {
  collect

  echo "L3m0nCTF finals server survey (script version ${SURVEY_VERSION})"
  echo "taken at ${NOW_UTC} on ${HOST}"
  echo "read-only: nothing on this machine was changed; the only file written is this report"
  if [ "$IS_ROOT" != "1" ]; then
    echo "note: not running as root; the firewall rules and the programs behind each port are not readable"
  fi

  section "SYSTEM"
  kv "hostname" "$HOST"
  kv "os" "$F_os"
  kv "kernel" "$F_kernel $F_arch"
  kv "virtualisation" "$F_virt"
  kv "uptime" "$(uptime -p 2>/dev/null || echo unknown)"
  kv "user" "$(id 2>/dev/null || echo unknown)"
  kv "time zone" "$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || echo unknown)"
  if [ -r /sys/module/apparmor/parameters/enabled ]; then kv "apparmor" "$(cat /sys/module/apparmor/parameters/enabled 2>/dev/null)"; fi
  if have getenforce; then kv "selinux" "$(getenforce 2>/dev/null)"; fi

  section "CPU AND MEMORY"
  kv "cpu model" "$(grep -m1 '^model name' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ *//')"
  kv "vcpu" "$F_vcpu"
  show free -m

  section "DISKS"
  show lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINT
  show df -hP -x tmpfs -x devtmpfs -x squashfs -x overlay
  show df -iP /
  kv "docker data folder free (GB)" "$F_docker_free_gb"

  section "CLOCK"
  kv "now (utc)" "$(date -u '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null)"
  kv "now (local)" "$(date '+%Y-%m-%d %H:%M:%S %Z' 2>/dev/null)"
  show timedatectl
  if have chronyc; then show chronyc tracking; fi

  section "NETWORK"
  show ip -br addr
  show ip -4 route
  show ip -br link
  echo "nameservers: $(grep '^nameserver' /etc/resolv.conf 2>/dev/null | awk '{printf "%s ", $2}')"
  echo "search domains: $(grep -E '^(search|domain)' /etc/resolv.conf 2>/dev/null | cut -d' ' -f2- | tr '\n' ' ')"
  for v in http_proxy https_proxy no_proxy HTTP_PROXY HTTPS_PROXY NO_PROXY; do
    if [ -n "${!v:-}" ]; then echo "$v is set in this shell (value not shown)"; fi
  done

  section "SOFTWARE"
  kv "python3" "$F_python3"
  kv "git" "$F_git"
  if have openssl; then kv "openssl" "$(openssl version 2>/dev/null | awk '{print $2}')"; else kv "openssl" "not installed"; fi
  for t in tar gzip zstd unzip rsync scp jq make sha256sum nft iptables ip ss chronyc timedatectl; do
    if have "$t"; then echo "present: $t"; else echo "missing: $t"; fi
  done
  echo "package sources (user names and passwords hidden):"
  grep -rhE '^(deb|deb-src|URIs:)' /etc/apt/sources.list /etc/apt/sources.list.d/ 2>/dev/null \
    | sed -E 's#(//)[^/@ ]+@#\1***@#g' | head -n 40

  section "DOCKER"
  kv "docker" "$F_docker"
  kv "compose" "$F_compose"
  if have docker && [ -n "$F_docker_root" ]; then
    show docker info --format 'server={{.ServerVersion}} storage={{.Driver}} cgroup={{.CgroupDriver}} root={{.DockerRootDir}} containers={{.Containers}} images={{.Images}}'
    show docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
    show docker images --format '{{.Repository}}:{{.Tag}}  {{.Size}}'
    show docker network ls
    if [ -r /etc/docker/daemon.json ]; then
      echo "daemon.json settings of interest:"
      grep -oE '"(iptables|live-restore|data-root|registry-mirrors|insecure-registries|userland-proxy|log-driver)"[^,}]*' /etc/docker/daemon.json 2>/dev/null
    else
      echo "no /etc/docker/daemon.json"
    fi
  else
    echo "(no docker details: docker is not installed or its daemon is not reachable from this account)"
  fi

  section "FIREWALL"
  if [ "$IS_ROOT" = "1" ]; then
    show iptables -V
    show iptables -S
    if iptables -S DOCKER-USER >/dev/null 2>&1; then show iptables -S DOCKER-USER; fi
    show nft list ruleset
    show ufw status
    if have firewall-cmd; then show firewall-cmd --state; fi
  else
    echo "(firewall rules need root rights; run again with root rights to include them)"
  fi

  section "LISTENING PORTS"
  if [ "$IS_ROOT" = "1" ]; then show ss -tulnp; else show ss -tuln; fi
  kv "in use between 3000 and 3999" "$F_ports_in_range"

  section "KERNEL SETTINGS"
  for k in net.ipv4.ip_forward net.ipv4.conf.all.rp_filter net.bridge.bridge-nf-call-iptables net.core.somaxconn \
           net.ipv4.ip_local_port_range net.netfilter.nf_conntrack_max net.ipv4.tcp_syncookies fs.file-max \
           vm.max_map_count vm.swappiness kernel.pid_max user.max_user_namespaces fs.inotify.max_user_watches; do
    printf '%-42s %s\n' "$k" "$(sysctl -n "$k" 2>/dev/null | tr '\t' ' ' || true)"
  done
  kv "open files limit (this shell)" "$(ulimit -n 2>/dev/null)"
  kv "process limit (this shell)" "$(ulimit -u 2>/dev/null)"
  echo "kernel modules: $(lsmod 2>/dev/null | awk '$1=="br_netfilter" || $1=="nf_conntrack" || $1=="overlay" || $1=="veth" {printf "%s ", $1}')"

  section "REACHABILITY"
  kv "dns" "$F_dns"
  kv "internet" "$F_internet"
  if [ "$PROBE" = "0" ]; then echo "internet check: skipped (--no-probe)"; fi
  if [ -n "$F_peer_lines" ]; then
    echo "peers named on the command line:"
    printf '%s' "$F_peer_lines"
  else
    echo "no peers named (use --peer HOST:PORT to test one)"
  fi

  section "SUMMARY"
  kv "survey_version" "$SURVEY_VERSION"
  kv "taken_at_utc" "$NOW_UTC"
  kv "hostname" "$HOST"
  kv "os" "$F_os"
  kv "kernel" "$F_kernel"
  kv "arch" "$F_arch"
  kv "virtualisation" "$F_virt"
  kv "vcpu" "$F_vcpu"
  kv "ram_mb" "$F_ram_mb"
  kv "swap_mb" "$F_swap_mb"
  kv "root_free_gb" "$F_root_free_gb"
  kv "docker_data_free_gb" "$F_docker_free_gb"
  kv "docker" "$F_docker"
  kv "compose" "$F_compose"
  kv "docker_image_store" "$F_image_store"
  kv "python3" "$F_python3"
  kv "git" "$F_git"
  kv "clock_synced" "$F_clock_synced"
  kv "addresses" "$F_addresses"
  kv "default_gateway" "$F_gateway"
  kv "listening_ports" "$F_listen_count"
  kv "ports_3000_3999_in_use" "$F_ports_in_range"
  kv "running_as_root" "$([ "$IS_ROOT" = "1" ] && echo yes || echo no)"
  kv "sudo_without_password" "$F_sudo"
  kv "internet" "$F_internet"
}

main 2>&1 | tee /dev/fd/9
exec 9>&-
echo
echo "Report saved to: $OUT (readable by you only). Send this file to the team, or paste the screen."
exit 0
