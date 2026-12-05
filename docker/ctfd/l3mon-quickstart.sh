# shellcheck shell=bash
# Sourced by l3mon-env.sh, and only when the environment name L3MON_QUICKSTART is switched on (the root compose.yaml does that).
#
# The quick start is the platform with nothing around it: one container, SQLite and files in /data (one Docker volume), no mail, no outside service,
# and no date in it. It makes what the production stack gets from its secret files and its rendered settings:
#
#   /data/quickstart/secret_key       the key that signs sessions, made on the first start and kept (sessions survive a restart)
#   /data/quickstart/admin_password   the organiser's password, made on the first start unless ADMIN_PASSWORD is given
#
# and the bare event settings: sign-up closed (the organisers make every account), no e-mail check, no start, no end, no team-size limit.
# CTFd only reads the password when it creates the organiser account, on the very first start: changing ADMIN_PASSWORD later changes nothing.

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

if [[ -n "${ADMIN_PASSWORD:-}" ]]; then
  PRESET_ADMIN_PASSWORD="${ADMIN_PASSWORD}"
else
  first_time=0
  [[ -s "${state}/admin_password" ]] || first_time=1
  make_value "${state}/admin_password" "''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))"
  PRESET_ADMIN_PASSWORD="$(<"${state}/admin_password")"
  if [[ "$first_time" == 1 ]]; then
    echo "[ L3MON ] First start: the organiser's name is '${ADMIN_NAME:-admin}' and the password is in ${state}/admin_password (docker compose exec ctfd cat ${state}/admin_password)." >&2
  fi
fi

export SECRET_KEY PRESET_ADMIN_PASSWORD
export PRESET_ADMIN_NAME="${ADMIN_NAME:-admin}"
export PRESET_ADMIN_EMAIL="${ADMIN_EMAIL:-admin@event.local}"
export DATABASE_URL="sqlite:///${data}/ctfd.db"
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
