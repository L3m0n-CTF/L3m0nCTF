#!/usr/bin/env bash
# tools/ops/cert-admin-setup.sh - ONE-TIME set-up on the platform VM, so that the organisers can correct a published certificate over SSH (cert-admin).
# Run it ON the VM, with sudo, from the repository checkout, and only after the owner's yes (docs/runbooks/22-verify-portal.md, "Correcting a certificate on
# the platform"):
#
#   sudo bash tools/ops/cert-admin-setup.sh --master /tmp/credentials.sqlite --template /tmp/par-template.svg --sponsors /tmp/sponsors \
#        --held-back L3M0N26-PAR-ZBJMZ --user OSLOGINNAME [--user OTHERNAME] [--dry-run]
#
#   --master FILE      the credentials database the live site was built from (the owner copies it up first). It is COPIED in; delete yours afterwards.
#                      Refused when a master is already on the VM (so an older file can never replace a newer one), unless --replace-master.
#   --template FILE    the certificate design the live site was built with (par-template.svg)
#   --sponsors DIR     the sponsor folder the live site was built with (sponsors.json and the logos)
#   --held-back CODES  codes that are valid in the database but NOT published (space separated, in one argument); none by default
#   --user NAME        an operating-system name that may correct certificates (repeat it). On this VM people sign in with OS Login: a name is the
#                      e-mail address with every character that is not a letter or a digit turned into _  (a.b@gmail.com -> a_b_gmail_com)
#   --site DIR         the folder nginx serves (default /etc/l3mon/verify/site)
#   --dry-run          say what it would do, change nothing (needs no sudo)
#
# What it does, and nothing else:
#   1. a group `l3mon-certs`: its members correct certificates. They get no sudo and no root: they run `cert-admin` as themselves;
#   2. /etc/l3mon/verify/private (root:l3mon-certs, 2770) with the credentials database (the master), the design and the sponsor folder, and backups/;
#   3. the live site folder gets the group and group write on its folders and files (no file is removed or changed; nginx still reads everything);
#   4. a root-owned copy of the tools in /opt/l3mon-cert-admin and the command /usr/local/bin/cert-admin;
#   5. /etc/l3mon/verify/cert-admin.conf (the held-back codes);
#   6. the users above join the group.
# Afterwards, as one of those users:  cert-admin selftest
set -euo pipefail

GROUP=l3mon-certs
PRIV=/etc/l3mon/verify/private
SITE=/etc/l3mon/verify/site
OPT=/opt/l3mon-cert-admin
BIN=/usr/local/bin/cert-admin
CONF=/etc/l3mon/verify/cert-admin.conf
WORK=/var/tmp/l3mon-cert-admin
PYTHON="${PYTHON:-python3}"
DRY=0
REPLACE=0
MASTER="" TEMPLATE="" SPONSORS="" HELD=""
USERS=()

die() { echo "STOP: $*" >&2; exit 1; }
say() { echo "== $*"; }
run() { if [ "$DRY" = 1 ]; then printf '   would run:'; printf ' %q' "$@"; echo; else "$@"; fi; }
usage() { sed -n '2,/^set -euo pipefail/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2; }

while [ $# -gt 0 ]; do
  case "$1" in
    --master) MASTER="${2:-}"; shift 2 ;;
    --template) TEMPLATE="${2:-}"; shift 2 ;;
    --sponsors) SPONSORS="${2:-}"; shift 2 ;;
    --held-back) HELD="${2:-}"; shift 2 ;;
    --user) USERS+=("${2:-}"); shift 2 ;;
    --site) SITE="${2:-}"; shift 2 ;;
    --replace-master) REPLACE=1; shift ;;
    --dry-run) DRY=1; shift ;;
    -h | --help) usage ;;
    *) echo "unknown option: $1" >&2; usage ;;
  esac
done

[ -n "$MASTER" ] && [ -n "$TEMPLATE" ] && [ -n "$SPONSORS" ] || { echo "--master, --template and --sponsors are needed" >&2; usage; }
[ "${#USERS[@]}" -gt 0 ] || die "name at least one user with --user"
if [ "$DRY" != 1 ] && [ "$(id -u)" != 0 ]; then die "run it with sudo (or add --dry-run to only look)"; fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
[ -d "$ROOT/tools/l3mon/verify" ] || die "run it from the repository checkout (no tools/l3mon/verify under $ROOT)"
[ -f "$SITE/build.json" ] || die "$SITE is not the published verification site (no build.json)"
[ -f "$MASTER" ] || die "no such file: $MASTER"
[ -f "$TEMPLATE" ] || die "no such file: $TEMPLATE"
[ -f "$SPONSORS/sponsors.json" ] || die "$SPONSORS holds no sponsors.json"
for code in $HELD; do
  [[ "$code" =~ ^L3M0N26-[A-Z]{3}-[A-Z0-9]{5}$ ]] || die "not a code: $code"
done
for u in "${USERS[@]}"; do
  [[ "$u" =~ ^[a-z_][a-z0-9_.-]{0,63}$ ]] || die "not a user name: $u (OS Login names are lower case letters, digits and _ , for example a_b_gmail_com)"
done
if [ -e "$PRIV/credentials.sqlite" ] && [ "$REPLACE" != 1 ]; then
  die "$PRIV/credentials.sqlite already exists: the master on this VM may be newer than yours. Look at it (cert-admin status); use --replace-master only if you are sure"
fi

say "the master you gave"
"$PYTHON" - "$MASTER" <<'PY'
import sqlite3, sys
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
ok = c.execute("pragma integrity_check").fetchone()[0]
rows = c.execute("select category, status, count(*) from credentials group by 1, 2").fetchall()
print("   integrity:", ok, "|", ", ".join(f"{a} {b} {n}" for a, b, n in rows))
sys.exit(0 if ok == "ok" and rows else 1)
PY
pages="$(ls "$SITE/c" 2>/dev/null | grep -c '\.html$' || true)"
echo "   live site: $pages certificate pages in $SITE/c"

say "1. the group $GROUP"
getent group "$GROUP" >/dev/null 2>&1 || run groupadd --system "$GROUP"

say "2. the private folder $PRIV"
run install -d -m 2770 -o root -g "$GROUP" "$PRIV" "$PRIV/backups" "$WORK"
run chmod 2770 "$PRIV" "$PRIV/backups" "$WORK"
run install -m 660 -o root -g "$GROUP" "$MASTER" "$PRIV/credentials.sqlite"
run install -m 640 -o root -g "$GROUP" "$TEMPLATE" "$PRIV/par-template.svg"
run rm -rf "$PRIV/sponsors"
run cp -r "$SPONSORS" "$PRIV/sponsors"
run chown -R root:"$GROUP" "$PRIV/sponsors"
run find "$PRIV/sponsors" -type d -exec chmod 750 {} +
run find "$PRIV/sponsors" -type f -exec chmod 640 {} +

say "3. the live site folder $SITE (group $GROUP may replace files; nothing is removed)"
run chgrp -R "$GROUP" "$SITE"
run find "$SITE" -type d -exec chmod 2775 {} +
run find "$SITE" -type f -exec chmod 664 {} +

say "4. the tools in $OPT and the command $BIN"
run rm -rf "$OPT"
run install -d -m 755 -o root -g root "$OPT"
run cp -r "$ROOT/tools/l3mon" "$OPT/l3mon"
run find "$OPT" -name __pycache__ -prune -exec rm -rf {} +
run chown -R root:root "$OPT"
if [ "$DRY" = 1 ]; then
  echo "   would write $BIN (PYTHONPATH=$OPT python3 -m l3mon.verify.admin)"
else
  cat > "$BIN" <<'WRAP'
#!/usr/bin/env bash
# the organisers' command for correcting a published certificate (docs/runbooks/22-verify-portal.md); written by tools/ops/cert-admin-setup.sh
export PYTHONPATH=/opt/l3mon-cert-admin PYTHONDONTWRITEBYTECODE=1
exec python3 -m l3mon.verify.admin "$@"
WRAP
  chown root:root "$BIN"
  chmod 755 "$BIN"
fi

say "5. the settings $CONF"
if [ "$DRY" = 1 ]; then
  echo "   would write $CONF with HELD_BACK=\"$HELD\""
else
  cat > "$CONF" <<CONFEOF
# written by tools/ops/cert-admin-setup.sh: the settings of cert-admin (the other keys have their default; see tools/l3mon/verify/admin.py)
HELD_BACK="$HELD"
CONFEOF
  chown root:root "$CONF"
  chmod 644 "$CONF"
fi

say "6. the users"
for u in "${USERS[@]}"; do
  if [ "$DRY" = 1 ]; then
    echo "   would add $u to $GROUP"
  elif getent group "$GROUP" | grep -Eq "(:|,)$u(,|$)"; then
    echo "   $u is already in $GROUP"
  elif gpasswd -a "$u" "$GROUP" >/dev/null 2>&1 || usermod -aG "$GROUP" "$u" >/dev/null 2>&1; then
    echo "   $u added to $GROUP"
  else
    echo "   COULD NOT add $u (the account may not exist yet: the person must have the OS Login role and sign in once). Then run:  sudo gpasswd -a $u $GROUP" >&2
  fi
done

say "done"
echo "   Now, as one of those users (a new SSH window, so the group is picked up):  cert-admin selftest"
[ "$DRY" = 1 ] && echo "   (this was a dry run: nothing was changed)"
exit 0
