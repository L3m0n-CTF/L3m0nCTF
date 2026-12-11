#!/usr/bin/env bash
# tools/ops/cert-admin-update.sh - bring the cert-admin tools on the platform VM up to date, and put the certificate designs (winners', finalists', and the
# organisers' stand-in) where cert-admin looks for them. Run it ON the VM, with sudo, from the repository checkout that holds the new tools, and only after the owner's yes (docs/runbooks/22-verify-portal.md,
# "The finals certificates"):
#
#   sudo bash tools/ops/cert-admin-update.sh --template-ach /tmp/ach-template.svg [--template-app /tmp/app-template.svg] [--template-org FILE] [--dry-run]
#
#   --template-ach FILE   the winners' design: byte for byte the file the winners' PDFs were printed from (it is COPIED in; delete yours afterwards)
#   --template-app FILE   the finalists' design, when finalists' certificates are published too
#   --template-org FILE   the organisers' stand-in design: tools/ops/cert-admin-org-design.svg of this checkout (the organisers' certificates are the designer's PDFs,
#                         nothing is printed from it; the server only needs it to tell them from ones it would have to print). Install it once, never change it
#   --replace-template    replace a design that is already there with a DIFFERENT one. Refused otherwise: every PDF printed from the old file would no longer match
#   --dry-run             say what it would do, change nothing (needs no sudo)
#
# What it does, and nothing else:
#   1. a root-owned copy of the tools in /opt/l3mon-cert-admin (the copy that was there is kept as /opt/l3mon-cert-admin.previous, one generation, so a bad update is undone with one mv);
#   2. the design files in /etc/l3mon/verify/private (root:l3mon-certs, 640), where cert-admin looks for them without any setting.
# It does NOT touch the credentials database, the live site, the settings file, the group or its members. Afterwards, as one of the organisers:
#   cert-admin upgrade-db       (once: five winning places)         cert-admin selftest
set -euo pipefail

# the places are the ones cert-admin-setup.sh made; the environment can name others (the tests run this in a scratch folder, never on a real system)
GROUP="${GROUP:-l3mon-certs}"
PRIV="${PRIV:-/etc/l3mon/verify/private}"
OPT="${OPT:-/opt/l3mon-cert-admin}"
BIN="${BIN:-/usr/local/bin/cert-admin}"
DRY=0
REPLACE=0
ACH="" APP="" ORG=""

die() { echo "STOP: $*" >&2; exit 1; }
say() { echo "== $*"; }
run() { if [ "$DRY" = 1 ]; then printf '   would run:'; printf ' %q' "$@"; echo; else "$@"; fi; }
usage() { sed -n '2,/^set -euo pipefail/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2; }

while [ $# -gt 0 ]; do
  case "$1" in
    --template-ach) ACH="${2:-}"; shift 2 ;;
    --template-app) APP="${2:-}"; shift 2 ;;
    --template-org) ORG="${2:-}"; shift 2 ;;
    --replace-template) REPLACE=1; shift ;;
    --dry-run) DRY=1; shift ;;
    -h | --help) usage ;;
    *) echo "unknown option: $1" >&2; usage ;;
  esac
done

if [ "$DRY" != 1 ] && [ "$(id -u)" != 0 ]; then die "run it with sudo (or add --dry-run to only look)"; fi
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
[ -d "$ROOT/tools/l3mon/verify" ] || die "run it from the repository checkout (no tools/l3mon/verify under $ROOT)"
[ -f "$ROOT/tools/l3mon/verify/achievers.py" ] || die "this checkout does not hold the finals tools (no tools/l3mon/verify/achievers.py): update the checkout first"
getent group "$GROUP" >/dev/null 2>&1 || die "the group $GROUP does not exist: cert-admin was never set up here (tools/ops/cert-admin-setup.sh)"
[ -d "$PRIV" ] || die "$PRIV does not exist: cert-admin was never set up here"
[ -f "$PRIV/credentials.sqlite" ] || die "$PRIV/credentials.sqlite does not exist: cert-admin was never set up here"
[ -x "$BIN" ] || die "$BIN does not exist: cert-admin was never set up here"
for f in "$ACH" "$APP" "$ORG"; do
  [ -z "$f" ] || [ -f "$f" ] || die "no such file: $f"
done
if [ -z "$ACH" ] && [ -z "$APP" ] && [ -z "$ORG" ]; then
  [ -f "$PRIV/ach-template.svg" ] || echo "   note: no winners' design is installed yet ($PRIV/ach-template.svg): give --template-ach before publishing winners"
  [ -f "$PRIV/org-template.svg" ] || echo "   note: no organisers' design is installed yet ($PRIV/org-template.svg): give --template-org before publishing the organisers"
fi

sha() { sha256sum "$1" | cut -d' ' -f1; }

place_design() {  # place_design NAME SOURCE: copy a design in, refusing to swap it for a different one unless told to
  local name="$1" src="$2" dest="$PRIV/$1"
  [ -n "$src" ] || return 0
  if [ -e "$dest" ] && [ "$(sha "$dest")" != "$(sha "$src")" ] && [ "$REPLACE" != 1 ]; then
    die "$dest is already there and is a DIFFERENT file: every PDF printed from it would no longer match. Use --replace-template only if you are sure"
  fi
  run install -m 640 -o root -g "$GROUP" "$src" "$dest"
  echo "   $name  sha256 $(sha "$src")"
}

say "1. the designs in $PRIV"
place_design ach-template.svg "$ACH"
place_design app-template.svg "$APP"
place_design org-template.svg "$ORG"
[ -n "$ACH$APP$ORG" ] || echo "   (no design was given: none is changed)"

say "2. the tools in $OPT (the copy that is there is kept as $OPT.previous)"
NEW="$OPT.new-$$"
run rm -rf "$NEW"
run install -d -m 755 -o root -g root "$NEW"
run cp -r "$ROOT/tools/l3mon" "$NEW/l3mon"
run find "$NEW" -name __pycache__ -prune -exec rm -rf {} +
run chown -R root:root "$NEW"
if [ "$DRY" = 1 ]; then
  echo "   would move $OPT to $OPT.previous and $NEW to $OPT"
else
  rm -rf "$OPT.previous"
  [ -e "$OPT" ] && mv "$OPT" "$OPT.previous"
  mv "$NEW" "$OPT"
  echo "   done. If it misbehaves: sudo rm -rf $OPT && sudo mv $OPT.previous $OPT"
fi

say "done"
echo "   Now, as one of the organisers (a new SSH window):  cert-admin upgrade-db   (once)   and then   cert-admin selftest"
[ "$DRY" = 1 ] && echo "   (this was a dry run: nothing was changed)"
exit 0
