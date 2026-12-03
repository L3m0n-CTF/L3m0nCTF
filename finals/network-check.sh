#!/usr/bin/env bash
# finals/network-check.sh: probe the network matrix from the machine this runs on, and say PASS or FAIL for each line.
#
# The matrix says what a source must and must not reach (made from finals.env, the same settings the firewall is built from):
#
#     cd tools && python -m l3mon finals matrix ../finals/finals.env --from s4 > ../finals/matrix-s4.txt          # on the crew laptop
#     bash finals/network-check.sh --matrix finals/matrix-s4.txt                                                  # on server S4
#
# Sources are s1 to s6 (run it on that server) and participant2 or participant3 (run it on a laptop in that VLAN). This script needs only bash,
# so the matrix file is all that has to be carried to the machine.
#
# "through" means packets get there: the connection is accepted, or refused because nothing listens. "blocked" means nothing answers within the
# timeout, which is what a dropping firewall does. A firewall that REJECTS would look like "through"; ours drops. Only TCP is probed.
set -u
export LC_ALL=C

usage() {
  cat <<'EOF'
usage: network-check.sh --matrix FILE [--timeout SECONDS] [--parallel N] [--only-failures]

Each line of the matrix file is: ADDRESS PORT through|blocked LABEL (lines starting with # are comments).
Prints PASS or FAIL per probe and a summary; exits 1 when any probe failed, 2 for a bad matrix or option.
EOF
}

MATRIX=""
TIMEOUT=2
PARALLEL=16
ONLY_FAIL=0
while [ $# -gt 0 ]; do
  case "$1" in
    --matrix) [ $# -ge 2 ] || { echo "network-check.sh: --matrix needs a file" >&2; usage >&2; exit 2; }; MATRIX="$2"; shift 2 ;;
    --timeout) [ $# -ge 2 ] || { echo "network-check.sh: --timeout needs seconds" >&2; usage >&2; exit 2; }; TIMEOUT="$2"; shift 2 ;;
    --parallel) [ $# -ge 2 ] || { echo "network-check.sh: --parallel needs a number" >&2; usage >&2; exit 2; }; PARALLEL="$2"; shift 2 ;;
    --only-failures) ONLY_FAIL=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "network-check.sh: unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[ -n "$MATRIX" ] || { echo "network-check.sh: --matrix is needed" >&2; usage >&2; exit 2; }
[ -r "$MATRIX" ] || { echo "network-check.sh: cannot read $MATRIX" >&2; exit 2; }
case "$TIMEOUT" in ''|*[!0-9]*) echo "network-check.sh: --timeout must be a whole number of seconds" >&2; exit 2 ;; esac
[ "$TIMEOUT" -ge 1 ] && [ "$TIMEOUT" -le 30 ] || { echo "network-check.sh: --timeout must be between 1 and 30" >&2; exit 2; }
case "$PARALLEL" in ''|*[!0-9]*) echo "network-check.sh: --parallel must be a number" >&2; exit 2 ;; esac
[ "$PARALLEL" -ge 1 ] && [ "$PARALLEL" -le 200 ] || { echo "network-check.sh: --parallel must be between 1 and 200" >&2; exit 2; }

ADDRS=(); PORTS=(); WANTS=(); LABELS=()
n=0
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in ''|'#'*) continue ;; esac
  # shellcheck disable=SC2086
  set -- $line
  n=$((n + 1))
  [ $# -ge 4 ] || { echo "network-check.sh: matrix line $n has fewer than four fields: $line" >&2; exit 2; }
  case "$1" in *[!0-9.]*|'') echo "network-check.sh: bad address in: $line" >&2; exit 2 ;; esac
  case "$2" in *[!0-9]*|'') echo "network-check.sh: bad port in: $line" >&2; exit 2 ;; esac
  [ "$2" -ge 1 ] && [ "$2" -le 65535 ] || { echo "network-check.sh: bad port in: $line" >&2; exit 2; }
  case "$3" in through|blocked) ;; *) echo "network-check.sh: the third field must be through or blocked: $line" >&2; exit 2 ;; esac
  ADDRS+=("$1"); PORTS+=("$2"); WANTS+=("$3"); LABELS+=("$4")
done < "$MATRIX"
[ "${#ADDRS[@]}" -gt 0 ] || { echo "network-check.sh: the matrix has no probes" >&2; exit 2; }

# probe ADDRESS PORT: prints "through" (accepted or refused) or "blocked" (no answer in time).
probe() {
  timeout "$TIMEOUT" bash -c 'exec 3<>"/dev/tcp/$0/$1"' "$1" "$2" 2>/dev/null
  case "$?" in
    124) echo blocked ;;
    *) echo through ;;
  esac
}

dir="$(mktemp -d)" || { echo "network-check.sh: cannot make a temporary folder" >&2; exit 2; }
trap 'rm -rf "$dir"' EXIT

echo "probing ${#ADDRS[@]} addresses from $(uname -n) (timeout ${TIMEOUT}s each, $PARALLEL at a time)"
for i in "${!ADDRS[@]}"; do
  while [ "$(jobs -rp | wc -l)" -ge "$PARALLEL" ]; do sleep 0.05; done
  ( probe "${ADDRS[$i]}" "${PORTS[$i]}" > "$dir/$i" ) &
done
wait

failed=0
for i in "${!ADDRS[@]}"; do
  got="$(cat "$dir/$i" 2>/dev/null)"
  if [ "$got" = "${WANTS[$i]}" ]; then
    [ "$ONLY_FAIL" = "1" ] || printf 'PASS  %-15s %-6s expected %-8s %s\n' "${ADDRS[$i]}" "${PORTS[$i]}" "${WANTS[$i]}" "${LABELS[$i]}"
  else
    failed=$((failed + 1))
    printf 'FAIL  %-15s %-6s expected %-8s got %-8s %s\n' "${ADDRS[$i]}" "${PORTS[$i]}" "${WANTS[$i]}" "${got:-nothing}" "${LABELS[$i]}"
  fi
done
echo "network-check: ${#ADDRS[@]} probes, $failed failed"
[ "$failed" -eq 0 ]
