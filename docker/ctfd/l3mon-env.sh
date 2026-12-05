# shellcheck shell=bash
# Sourced by l3mon-entrypoint and l3mon-run. Reads the platform's secrets from files and exports them as environment
# variables. CTFd cannot read a secret from a file itself; this keeps every secret out of the compose file, out of
# `docker inspect`, and out of the image.
#
#   /run/secrets/<NAME>             one secret per file (Docker secrets)
#   /run/config/preset_configs.json CTFd's PRESET_CONFIGS settings, rendered from the event settings file
#   L3MON_QUICKSTART=1              no secret files at all: l3mon-quickstart.sh makes them (see there)

for name in SECRET_KEY DATABASE_PASSWORD REDIS_PASSWORD PRESET_ADMIN_PASSWORD PRESET_ADMIN_TOKEN MAIL_PASSWORD; do  # (MAIL_PASSWORD only in production; an empty file means no mail login)
  file="/run/secrets/${name}"
  if [[ -f "$file" ]]; then
    value="$(<"$file")"
    export "${name}=${value}"
  fi
done

if [[ -f /run/config/preset_configs.json ]]; then
  PRESET_CONFIGS="$(<"/run/config/preset_configs.json")"
  export PRESET_CONFIGS
fi

# The quick start (the root compose.yaml): one container, no secret files. It never runs next to the production files: a container that has them is a
# production container, and one that asks for both is a mistake worth stopping on.
case "${L3MON_QUICKSTART:-}" in
  1 | true | yes | on)
    if [[ -f /run/secrets/SECRET_KEY || -f /run/config/preset_configs.json ]]; then
      echo "[ ERROR ] L3MON_QUICKSTART is on, but this container has the production secrets or settings. Refusing to start." >&2
      exit 1
    fi
    # shellcheck source=docker/ctfd/l3mon-quickstart.sh
    source /usr/local/lib/l3mon-quickstart.sh
    ;;
esac

if [[ -z "${SECRET_KEY:-}" ]]; then
  echo "[ ERROR ] SECRET_KEY is not set. Refusing to start: sessions would not survive a restart." >&2
  exit 1
fi
