#!/usr/bin/env bash
# finals/firewall.sh: load one server's firewall (rules from finals.env) with a safety net.
#
# The servers are reached over SSH and nobody can walk up to them, so a wrong rule must not be able to lock the crew out for good.
#   apply   loads the rules and starts a timer that deletes them again after --revert-after seconds (default 90)
#   confirm cancels the timer and keeps the rules, also after a reboot; run it from a NEW session, to prove that the rules let you in
#   revert  removes the rules now and cancels the timer
# The rules live in their own table (inet l3mon_finals). Nothing else is touched, so Docker's own rules keep working.
#
#     sudo bash finals/firewall.sh show    --config finals/finals.env --role s3     # print the rules, change nothing
#     sudo bash finals/firewall.sh check   --config finals/finals.env --role s3     # ask nft to check them, load nothing
#     sudo bash finals/firewall.sh apply   --config finals/finals.env --role s3     # load, with the timer running
#     sudo bash finals/firewall.sh confirm --role s3                                # from a second SSH session: keep them
set -u
export LC_ALL=C

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE="${L3MON_FINALS_STATE:-/etc/l3mon-finals}"
TABLE="l3mon_finals"
UNIT="l3mon-finals-firewall.service"
PIDFILE="$STATE/revert.pid"

usage() {
  cat <<'EOF'
usage: firewall.sh show    --config FILE --role ROLE
       firewall.sh check   --config FILE --role ROLE [--allow-unconfirmed]
       firewall.sh apply   --config FILE --role ROLE [--revert-after SECONDS] [--allow-unconfirmed]
       firewall.sh confirm --role ROLE
       firewall.sh revert
       firewall.sh status

ROLE is s1, s2, s3, s4, s5 or s6. apply starts a timer that removes the rules again (default 90 seconds) unless
confirm is run from a second session. apply and check refuse values that are not confirmed with ICTS
(CONFIRMED_WITH_ICTS=yes in the settings file) unless --allow-unconfirmed is given, which is for trying things out.
EOF
}

die() { echo "firewall.sh: $*" >&2; exit 1; }
bad_usage() { echo "firewall.sh: $*" >&2; usage >&2; exit 2; }

CMD="${1:-}"
[ -n "$CMD" ] || bad_usage "a command is needed"
shift
case "$CMD" in
  show|check|apply|confirm|revert|status) ;;
  -h|--help) usage; exit 0 ;;
  *) bad_usage "unknown command: $CMD" ;;
esac

CONFIG=""
ROLE=""
REVERT_AFTER=90
ALLOW_UNCONFIRMED=0
while [ $# -gt 0 ]; do
  case "$1" in
    --config) [ $# -ge 2 ] || bad_usage "--config needs a file"; CONFIG="$2"; shift 2 ;;
    --role) [ $# -ge 2 ] || bad_usage "--role needs a role"; ROLE="$2"; shift 2 ;;
    --revert-after) [ $# -ge 2 ] || bad_usage "--revert-after needs a number of seconds"; REVERT_AFTER="$2"; shift 2 ;;
    --allow-unconfirmed) ALLOW_UNCONFIRMED=1; shift ;;
    *) bad_usage "unknown option: $1" ;;
  esac
done

case "$REVERT_AFTER" in ''|*[!0-9]*) bad_usage "--revert-after must be a whole number of seconds" ;; esac
[ "$REVERT_AFTER" -ge 3 ] && [ "$REVERT_AFTER" -le 3600 ] || bad_usage "--revert-after must be between 3 and 3600 seconds"
case "$ROLE" in ''|s1|s2|s3|s4|s5|s6) ;; *) bad_usage "unknown role: $ROLE" ;; esac
case "$CMD" in
  show|check|apply) [ -n "$CONFIG" ] && [ -n "$ROLE" ] || bad_usage "$CMD needs --config and --role" ;;
  confirm) [ -n "$ROLE" ] || bad_usage "confirm needs --role" ;;
esac

tool() { PYTHONPATH="$REPO/tools" python3 -m l3mon "$@"; }
is_root() { [ "$(id -u)" = "0" ]; }
need_root() { is_root || die "$CMD loads or removes firewall rules: run it with root rights"; }
need_nft() { command -v nft >/dev/null 2>&1 || die "nft is not installed on this machine"; }
table_loaded() { nft list table inet "$TABLE" >/dev/null 2>&1; }

# S3 passes participants' connections on to the challenge hosts, which the kernel only does with IP forwarding on. Without it the rules would load
# and every instance would stay unreachable, so apply refuses first (nothing is loaded yet) and says what to type.
need_forwarding() {
  [ "$ROLE" = "s3" ] || return 0
  local f="${L3MON_FINALS_IP_FORWARD_FILE:-/proc/sys/net/ipv4/ip_forward}"
  [ "$(cat "$f" 2>/dev/null)" = "1" ] && return 0
  die "S3 forwards the participants' connections to the challenge hosts, and IP forwarding is off on this machine. Turn it on, and keep it on after a reboot:
    sudo sysctl -w net.ipv4.ip_forward=1
    echo 'net.ipv4.ip_forward=1' | sudo tee /etc/sysctl.d/90-l3mon-forward.conf
  then run apply again. Nothing was loaded."
}

check_settings() {
  if [ "$ALLOW_UNCONFIRMED" = "1" ]; then
    tool finals check "$CONFIG" --allow-unconfirmed || die "the settings file has problems (listed above)"
  else
    tool finals check "$CONFIG" || die "the settings file is not ready (listed above)"
  fi
}

# Stop a pending timer, if there is one.
cancel_timer() {
  if [ -f "$PIDFILE" ]; then
    local pid
    pid="$(cat "$PIDFILE" 2>/dev/null)"
    case "$pid" in ''|*[!0-9]*) ;; *) kill -- "-$pid" 2>/dev/null || kill "$pid" 2>/dev/null ;; esac
    rm -f "$PIDFILE"
  fi
}

case "$CMD" in
  show)
    tool finals firewall "$CONFIG" --role "$ROLE" || exit 1
    ;;

  check)
    need_nft
    check_settings
    tmp="$(mktemp)" || die "cannot make a temporary file"
    tool finals firewall "$CONFIG" --role "$ROLE" > "$tmp" || { rm -f "$tmp"; exit 1; }
    if nft -c -f "$tmp"; then echo "OK: nft accepts the rules for $ROLE (nothing was loaded)"; rc=0; else echo "FAIL: nft refused the rules (see above)"; rc=1; fi
    rm -f "$tmp"
    exit "$rc"
    ;;

  apply)
    need_root
    need_nft
    check_settings
    need_forwarding
    umask 077
    mkdir -p "$STATE" || die "cannot create $STATE"
    chmod 700 "$STATE"
    pending="$STATE/$ROLE.pending.nft"
    tool finals firewall "$CONFIG" --role "$ROLE" > "$pending" || die "the rules could not be built"
    nft -c -f "$pending" || die "nft refused the rules; nothing was loaded"
    cancel_timer
    # The timer first: if anything below went wrong half way, the rules still disappear on their own.
    setsid nohup bash -c 'sleep "$1"; nft delete table inet l3mon_finals 2>/dev/null; rm -f "$2"' _ "$REVERT_AFTER" "$PIDFILE" >/dev/null 2>&1 &
    echo "$!" > "$PIDFILE"
    nft -f "$pending" || { cancel_timer; die "nft could not load the rules; nothing is changed"; }
    echo "APPLIED the rules for $ROLE. They remove themselves in $REVERT_AFTER seconds."
    echo "Now open a NEW SSH session to this server and check that it still works (and the checks of finals/README.md)."
    echo "If it does, keep the rules:   sudo bash finals/firewall.sh confirm --role $ROLE"
    echo "If it does not, do nothing: the safety timer removes the rules."
    ;;

  confirm)
    need_root
    need_nft
    pending="$STATE/$ROLE.pending.nft"
    if ! table_loaded || [ ! -f "$pending" ]; then
      die "nothing to confirm for $ROLE: the rules are not loaded (the safety timer may have removed them already); run apply again"
    fi
    cancel_timer
    umask 077
    mv "$pending" "$STATE/$ROLE.nft" || die "cannot save the rules"
    chmod 600 "$STATE/$ROLE.nft"
    if [ "${L3MON_FINALS_NO_SYSTEMD:-0}" = "1" ]; then
      echo "CONFIRMED: the rules for $ROLE are kept until the next reboot (the boot unit was not installed: L3MON_FINALS_NO_SYSTEMD=1)."
    else
      nft_bin="$(command -v nft)"
      cat > "/etc/systemd/system/$UNIT" <<EOF
[Unit]
Description=L3m0nCTF finals firewall ($ROLE)
DefaultDependencies=no
Before=network-pre.target
Wants=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=$nft_bin -f $STATE/$ROLE.nft
ExecStop=-$nft_bin delete table inet $TABLE

[Install]
WantedBy=multi-user.target
EOF
      systemctl daemon-reload && systemctl enable "$UNIT" >/dev/null 2>&1 || die "the rules are kept now, but the boot unit could not be enabled"
      echo "CONFIRMED: the rules for $ROLE are kept and will be loaded again at every boot ($UNIT)."
    fi
    ;;

  revert)
    need_root
    need_nft
    cancel_timer
    if table_loaded; then nft delete table inet "$TABLE" || die "could not remove the rules"; fi
    if [ "${L3MON_FINALS_NO_SYSTEMD:-0}" != "1" ] && command -v systemctl >/dev/null 2>&1; then
      systemctl disable "$UNIT" >/dev/null 2>&1
    fi
    echo "REVERTED: the finals rules are not loaded and no timer is pending."
    ;;

  status)
    need_nft
    if table_loaded; then echo "rules: loaded (table inet $TABLE)"; else echo "rules: not loaded"; fi
    if [ -f "$PIDFILE" ]; then echo "safety timer: pending (the rules will be removed unless confirmed)"; else echo "safety timer: none"; fi
    ls "$STATE"/*.nft 2>/dev/null | sed 's/^/saved: /'
    ;;
esac
exit 0
