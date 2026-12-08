# shellcheck shell=bash
# Sourced by l3mon-env.sh, and only when the environment name L3MON_QUICKSTART is switched on (the root compose.yaml does that).
#
# The standalone platform uses MariaDB and Redis. It generates its session key and event settings on the platform container.
#
#   /data/quickstart/secret_key       the key that signs sessions, made on the first start and kept (sessions survive a restart)
#
# and the bare event settings: sign-up closed (the organisers make every account), no e-mail check, no start, no end, no team-size limit.
# CTFd reads PRESET_ADMIN_PASSWORD from its mounted secret when it creates the organiser on a fresh database.

data="${L3MON_DATA_DIR:-/data}"
state="${data}/quickstart"

if ! mkdir -p "$state" 2>/dev/null || ! chmod 700 "$state" 2>/dev/null; then
  echo "[ ERROR ] The quick start needs a folder it can write: ${state}. Mount a volume at ${data} that user 1001 owns (the compose.yaml does)." >&2
  exit 1
fi

# One value per file, made once. Python is used because it is the one random source every image of ours has (no od, openssl or base64 needed).
make_value() {  # make_value FILE PYTHON_EXPRESSION
  if [[ ! -s "$1" ]]; then
    (umask 077 && /opt/venv/bin/python -c "import secrets, string; print(${2}, end='')" >"$1")
  fi
}

make_value "${state}/secret_key" "secrets.token_hex(32)"
SECRET_KEY="$(<"${state}/secret_key")"

if [[ "${DATABASE_PROTOCOL:-}" != "mysql+pymysql" || -z "${DATABASE_HOST:-}" || -z "${DATABASE_PASSWORD:-}" || -n "${DATABASE_URL:-}" ]]; then
  echo "[ ERROR ] The standalone release requires MariaDB through DATABASE_HOST and the database secret. Refusing to start." >&2
  exit 1
fi
if [[ -z "${REDIS_HOST:-}" || -z "${REDIS_PASSWORD:-}" || -z "${PRESET_ADMIN_PASSWORD:-}" ]]; then
  echo "[ ERROR ] The standalone release requires Redis and the organiser password secret. Refusing to start." >&2
  exit 1
fi

export SECRET_KEY
export PRESET_ADMIN_NAME="${ADMIN_NAME:-tifac-core-admin}"
export PRESET_ADMIN_EMAIL="${ADMIN_EMAIL:-admin@event.local}"
export UPLOAD_FOLDER="${data}/uploads"
export L3MON_MANUAL_ACCOUNTS=1

# CTFd's own PRESET_CONFIGS: the settings the setup page would ask for, so the page is skipped. The name of the event is the only one a person may choose.
PRESET_CONFIGS="$(/opt/venv/bin/python -c "
import json, os
print(json.dumps({
    'setup': True,
    'ctf_name': os.environ.get('EVENT_NAME') or 'L3m0nCTF',
    'ctf_description': '',
    'ctf_theme': 'l3mon',
    'user_mode': 'teams',
    'challenge_visibility': 'private',
    'account_visibility': 'private',
    'score_visibility': 'public',
    'registration_visibility': 'private',
    'verify_emails': False,
    'view_after_ctf': True,
    'view_self_submissions': False,
    'oauth_client_id': '',
    'oauth_client_secret': '',
}))
")"
export PRESET_CONFIGS
