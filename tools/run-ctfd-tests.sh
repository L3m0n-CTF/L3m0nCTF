#!/usr/bin/env bash
# Run CTFd's own test suite inside an image, as a throwaway container.
#
#   tools/run-ctfd-tests.sh IMAGE [OVERRIDES_FILE] [-- PYTEST_ARGS...]
#
# IMAGE           the image whose CTFd source and installed packages are tested
# OVERRIDES_FILE  optional pip requirements file applied on top (the dependency upgrades being tried)
# PYTEST_ARGS     passed to pytest (default: the whole suite on two workers)
#
# The test-only packages (pytest and friends) are installed inside the throwaway container and never end up in an image.
# L3MON_MOUNT_PLUGINS=1 runs the plugins in the working tree instead of the ones baked into the image (no rebuild needed).
#
# The plugin tests pretend to run on a made-up day of a round (tests/support/l3mon_testday.py), always 60 days after the real day, so no test depends on
# today's date. L3MON_TEST_DAY=YYYY-MM-DD fixes that day to reproduce a run. L3MON_TEST_FAKETIME_DAYS=N (a whole number, negative for the past) moves the REAL
# clock of the throwaway container by N days with libfaketime: that is how to prove the suite passes on some other day (it installs the package, so it needs the internet).
# libfaketime has one known artifact per mode (see the comment where it is set up): run a day twice, once as it is and once with L3MON_TEST_FAKETIME_MONOTONIC=1.
set -euo pipefail

image="${1:?usage: run-ctfd-tests.sh IMAGE [OVERRIDES_FILE] [-- PYTEST_ARGS...]}"
shift
overrides=""
if [[ $# -gt 0 && "$1" != "--" ]]; then
  overrides="$1"
  shift
fi
if [[ $# -gt 0 && "$1" == "--" ]]; then shift; fi
pytest_args=("$@")
if [[ ${#pytest_args[@]} -eq 0 ]]; then pytest_args=(-q -n 2 -p no:randomly tests); fi

mounts=()
pip_overrides=""
if [[ -n "$overrides" ]]; then
  mounts+=(-v "$(cd "$(dirname "$overrides")" && pwd -W 2>/dev/null || pwd):/over:ro")
  pip_overrides="/opt/venv/bin/pip install --no-cache-dir -q --upgrade -r /over/$(basename "$overrides") && /opt/venv/bin/pip check &&"
fi

# our own plugin tests are mounted read-only at /l3mon_tests/<plugin>, so `-- -q /l3mon_tests` runs only them
repo_root="$(cd "$(dirname "$0")/.." && (pwd -W 2>/dev/null || pwd))"
for tests in "$repo_root"/plugins/l3mon_*/tests; do
  [[ -d "$tests" ]] && mounts+=(-v "$tests:/l3mon_tests/$(basename "$(dirname "$tests")"):ro")
done

# L3MON_MOUNT_PLUGINS=1 tests the working-tree plugins (mounted read-only over the image's copies) without rebuilding the image
if [[ "${L3MON_MOUNT_PLUGINS:-}" == "1" ]]; then
  for plugin in "$repo_root"/plugins/l3mon_*; do
    [[ -d "$plugin" ]] && mounts+=(-v "$plugin:/opt/CTFd/CTFd/plugins/$(basename "$plugin"):ro")
  done
  # and the theme, so a page can be tried without rebuilding the image
  [[ -d "$repo_root/ui/theme/l3mon" ]] && mounts+=(-v "$repo_root/ui/theme/l3mon:/opt/CTFd/CTFd/themes/l3mon:ro")
fi

# the helper that gives every plugin test its made-up day of the round, on the path of the tests
mounts+=(-v "$repo_root/tests/support:/l3mon_support:ro")
envs=(-e PYTHONPATH=/l3mon_support)
[[ -n "${L3MON_TEST_DAY:-}" ]] && envs+=(-e "L3MON_TEST_DAY=$L3MON_TEST_DAY")
faketime_days="${L3MON_TEST_FAKETIME_DAYS:-}"
if [[ -n "$faketime_days" && ! "$faketime_days" =~ ^-?[0-9]+$ ]]; then
  echo "run-ctfd-tests.sh: L3MON_TEST_FAKETIME_DAYS must be a whole number of days (negative for the past), not '$faketime_days'" >&2
  exit 2
fi
envs+=(-e "FAKETIME_DAYS=$faketime_days" -e "FAKETIME_MONOTONIC=${L3MON_TEST_FAKETIME_MONOTONIC:-}")

export MSYS_NO_PATHCONV=1
docker run --rm --user root "${mounts[@]}" "${envs[@]}" --entrypoint bash "$image" -c "
  set -e
  # the platform image has no pip (it is removed on purpose); this throwaway container gets the bundled one back
  /opt/venv/bin/python -m ensurepip --default-pip >/dev/null
  ${pip_overrides}
  /opt/venv/bin/pip install --no-cache-dir -q pytest==8.4.2 pytest-xdist==3.8.0 moto==4.1.11 Faker==4.1.0 psycopg2-binary==2.9.6 coverage==7.10.7
  if [ -n \"\$FAKETIME_DAYS\" ]; then
    # move the real clock of every process in this container (an offset, so the xdist workers agree); installed last, so that pip and apt run on the true clock.
    # The monotonic clock carries no date, so by default it is left alone (L3MON_TEST_FAKETIME_MONOTONIC=1 moves it too). libfaketime has one known artifact in
    # each mode, and neither is a date dependency of ours: left alone, time.sleep fails with EINVAL (two tests in l3mon_scoring/test_voids.py); moved, the thread
    # timeouts misbehave (two tests in l3mon_ops/test_ops_readyz.py). So a full proof of a day is the two modes, and every test passes in at least one of them.
    apt-get update -qq >/dev/null && apt-get install -y -qq faketime >/dev/null
    export LD_PRELOAD=\$(ls /usr/lib/*/faketime/libfaketime.so.1 | head -1)
    export FAKETIME=\"\$( [ \"\$FAKETIME_DAYS\" -ge 0 ] && echo +\$FAKETIME_DAYS || echo \$FAKETIME_DAYS )d\" FAKETIME_NO_CACHE=1
    [ -n \"\$FAKETIME_MONOTONIC\" ] || export FAKETIME_DONT_FAKE_MONOTONIC=1
    echo \"the real clock of this run is moved by \$FAKETIME_DAYS days: now it is \$(date -u)\"
  fi
  cd /opt/CTFd
  exec /opt/venv/bin/python -m pytest ${pytest_args[*]}
"
