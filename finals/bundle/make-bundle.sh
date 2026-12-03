#!/usr/bin/env bash
# finals/bundle/make-bundle.sh: put every image the stack needs into one folder that can be carried to servers with no internet.
#
# Run it on a machine that has Docker and the internet (the crew laptop). It pulls what is pinned by digest, checks that the images built from this
# repository exist, saves them all into one images.tar with a manifest and checksums, and copies load-bundle.sh next to them.
# The folder is then copied to each server (USB stick, scp) and load-bundle.sh is run there.
#
#     tools/compose.sh build                                    # builds l3mon/ctfd, l3mon/instancer and l3mon/instance-router once
#     bash finals/bundle/make-bundle.sh --out finals-bundle     # collects them and every pinned third-party image
#     bash finals/bundle/make-bundle.sh --out finals-bundle --extra myregistry/challenge@sha256:...   # challenge images are added with --extra
set -u
export LC_ALL=C

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

usage() {
  cat <<'EOF'
usage: make-bundle.sh --out DIR [--refs-file FILE] [--extra REF]... [--skip-pull]

Collects images into DIR/images.tar (with manifest.txt, SHA256SUMS and load-bundle.sh) for servers that have no internet.
  --out DIR         the folder to create (it must not exist yet)
  --refs-file FILE  use exactly the references in FILE (one per line, # comments) instead of reading deploy/compose/*.yml
  --extra REF       add an image, for example a challenge image pinned by digest (can be given several times)
  --skip-pull       do not pull; every image must already be on this machine
Images pinned by digest (name:tag@sha256:...) are pulled; images built from this repository (l3mon/...) must already exist.
EOF
}

OUT=""
REFS_FILE=""
EXTRA=()
PULL=1
while [ $# -gt 0 ]; do
  case "$1" in
    --out) [ $# -ge 2 ] || { echo "make-bundle.sh: --out needs a folder" >&2; usage >&2; exit 2; }; OUT="$2"; shift 2 ;;
    --refs-file) [ $# -ge 2 ] || { echo "make-bundle.sh: --refs-file needs a file" >&2; usage >&2; exit 2; }; REFS_FILE="$2"; shift 2 ;;
    --extra) [ $# -ge 2 ] || { echo "make-bundle.sh: --extra needs an image reference" >&2; usage >&2; exit 2; }; EXTRA+=("$2"); shift 2 ;;
    --skip-pull) PULL=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "make-bundle.sh: unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done
[ -n "$OUT" ] || { echo "make-bundle.sh: --out is needed" >&2; usage >&2; exit 2; }
[ ! -e "$OUT" ] || { echo "make-bundle.sh: $OUT already exists; choose a new folder (a bundle is never overwritten)" >&2; exit 1; }
command -v docker >/dev/null 2>&1 || { echo "make-bundle.sh: docker is not installed here" >&2; exit 1; }
docker info >/dev/null 2>&1 || { echo "make-bundle.sh: the Docker daemon does not answer; start Docker first" >&2; exit 1; }

# The list of references.
REFS=()
if [ -n "$REFS_FILE" ]; then
  [ -r "$REFS_FILE" ] || { echo "make-bundle.sh: cannot read $REFS_FILE" >&2; exit 1; }
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%%#*}"; line="$(echo "$line" | tr -d '[:space:]')"
    [ -n "$line" ] && REFS+=("$line")
  done < "$REFS_FILE"
else
  while IFS= read -r ref; do
    ref="$(echo "$ref" | sed -E 's/\$\{[A-Za-z_]+:-([^}]*)\}/\1/g')"
    case "$ref" in
      *'${'*) echo "skipped (needs a value you must give): $ref  -> add the image with --extra" >&2; continue ;;
    esac
    REFS+=("$ref")
  done < <(grep -hE '^[[:space:]]+image:' "$REPO"/deploy/compose/*.yml | sed -E 's/^[[:space:]]+image:[[:space:]]*//; s/[[:space:]]+#.*$//; s/^"//; s/"$//' | sort -u)
fi
for e in ${EXTRA[@]+"${EXTRA[@]}"}; do REFS+=("$e"); done
[ "${#REFS[@]}" -gt 0 ] || { echo "make-bundle.sh: no image references found" >&2; exit 1; }

# Pull the pinned ones; check the local ones.
SAVE=()
MANIFEST=""
for ref in "${REFS[@]}"; do
  if [[ "$ref" == *@sha256:* ]]; then
    if [ "$PULL" = "1" ]; then
      echo "pulling $ref"
      docker pull -q "$ref" >/dev/null || { echo "make-bundle.sh: cannot pull $ref" >&2; exit 1; }
    fi
    docker image inspect "$ref" >/dev/null 2>&1 || { echo "make-bundle.sh: $ref is not on this machine (pull it, or leave out --skip-pull)" >&2; exit 1; }
    base="${ref%@*}"
    last="${base##*/}"
    if [[ "$last" == *:* ]]; then name="$base"; else name="${base}:bundled"; fi
    # Keep the name with the image: a digest-only reference loses it, and then name@sha256 cannot be found after loading.
    docker tag "$ref" "$name" || { echo "make-bundle.sh: cannot tag $ref" >&2; exit 1; }
  else
    docker image inspect "$ref" >/dev/null 2>&1 || {
      echo "make-bundle.sh: $ref is not on this machine. Build it first (for the l3mon images: tools/compose.sh build, see README.md), then run this again." >&2
      exit 1
    }
    name="$ref"
  fi
  SAVE+=("$name")
  MANIFEST+="${ref}"$'\t'"${name}"$'\n'
done

mkdir -p "$OUT" || { echo "make-bundle.sh: cannot create $OUT" >&2; exit 1; }
echo "saving ${#SAVE[@]} images (this can take a few minutes)"
docker save "${SAVE[@]}" -o "$OUT/images.tar" || { echo "make-bundle.sh: docker save failed" >&2; rm -rf "$OUT"; exit 1; }
printf '%s' "$MANIFEST" > "$OUT/manifest.txt"
cp "$REPO/finals/bundle/load-bundle.sh" "$OUT/load-bundle.sh"
(cd "$OUT" && sha256sum images.tar manifest.txt load-bundle.sh > SHA256SUMS)
size="$(du -h "$OUT/images.tar" | cut -f1)"
echo "bundle ready in $OUT: ${#SAVE[@]} images, images.tar is $size"
echo "Copy the whole folder to each server and run there:   bash load-bundle.sh"
exit 0
