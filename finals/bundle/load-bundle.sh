#!/usr/bin/env bash
# finals/bundle/load-bundle.sh: load a bundle made by make-bundle.sh on a server, and prove that every image is there under the name the stack asks for.
#
#     bash load-bundle.sh                 # from inside the bundle folder
#     bash load-bundle.sh --dir /srv/finals-bundle
#
# It checks the checksums first and loads nothing if they do not match. After loading, every reference in manifest.txt is looked up exactly as
# compose and the instancer will ask for it (name@sha256:digest) and reported PASS or FAIL.
set -u
export LC_ALL=C

usage() {
  cat <<'EOF'
usage: load-bundle.sh [--dir DIR]

Checks DIR/SHA256SUMS (default: the folder this script is in), loads DIR/images.tar into Docker and reports PASS or FAIL for every reference in
DIR/manifest.txt. Exits 1 when anything is wrong.
EOF
}

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) [ $# -ge 2 ] || { echo "load-bundle.sh: --dir needs a folder" >&2; usage >&2; exit 2; }; DIR="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "load-bundle.sh: unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[ -d "$DIR" ] || { echo "load-bundle.sh: $DIR is not a folder" >&2; exit 1; }
for f in images.tar manifest.txt SHA256SUMS; do
  [ -f "$DIR/$f" ] || { echo "load-bundle.sh: $DIR/$f is missing" >&2; exit 1; }
done
command -v docker >/dev/null 2>&1 || { echo "load-bundle.sh: docker is not installed here" >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "load-bundle.sh: the Docker daemon does not answer (is it running, and are you in the docker group or root?)" >&2; exit 1; }

echo "checking the checksums"
if ! (cd "$DIR" && sha256sum -c SHA256SUMS >/dev/null 2>&1); then
  echo "load-bundle.sh: the checksum of a file does not match SHA256SUMS: the bundle is damaged or was changed. Copy it again. Nothing was loaded." >&2
  (cd "$DIR" && sha256sum -c SHA256SUMS 2>&1 | grep -v ': OK$' >&2)
  exit 1
fi
echo "checksums OK"

echo "loading images.tar (this can take a few minutes)"
docker load -i "$DIR/images.tar" >/dev/null || { echo "load-bundle.sh: docker load failed" >&2; exit 1; }

fail=0
total=0
while IFS=$'\t' read -r ref name; do
  [ -n "$ref" ] || continue
  total=$((total + 1))
  if docker image inspect "$ref" >/dev/null 2>&1; then
    echo "PASS  $ref"
  else
    echo "FAIL  $ref   (loaded as $name, but not found under this reference)"
    fail=$((fail + 1))
  fi
done < "$DIR/manifest.txt"

echo "load-bundle: $total images, $fail missing"
if [ "$fail" -gt 0 ]; then
  if docker info --format '{{.DriverStatus}}' 2>/dev/null | grep -q 'io.containerd.snapshotter.v1'; then
    echo "The containerd image store is on, so the image really is missing: check the bundle." >&2
  else
    echo "This Docker uses the classic image store, which forgets the digest of a loaded image. Switch on the containerd image store" >&2
    echo "(in /etc/docker/daemon.json: { \"features\": { \"containerd-snapshotter\": true } }, then restart Docker), load the bundle again, and run this check again." >&2
  fi
  exit 1
fi
exit 0
