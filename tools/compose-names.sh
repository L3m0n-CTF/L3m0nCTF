#!/usr/bin/env bash
# Sourced (never run) by every tool that has to name a container, network or volume of a running compose project:
#
#   source "$(dirname "${BASH_SOURCE[0]}")/compose-names.sh"        (from tools/ops/: ../compose-names.sh)
#   docker exec -i "$(l3mon_container db)" mariadb ...
#
# Nothing here assumes the project is called "l3mon". Docker compose names what it creates after the project (COMPOSE_PROJECT_NAME, `-p`, or the file's own
# `name:`), so a name like `<project>-db-1` is only the name under one project. But compose also labels every object with its project and with the service, network or
# volume key it came from, and that never changes: the object is found by those labels.
#
#   l3mon_container SERVICE   the name of the project's container for that service        (SERVICE as written under `services:`)
#   l3mon_network KEY         the name of the project's network                           (KEY as written under `networks:`)
#   l3mon_volume KEY          the name of the project's volume                            (KEY as written under `volumes:`)
#   l3mon_project_of ID       the project a running container belongs to
#
# The project is COMPOSE_PROJECT_NAME when it is set. When it is not, the object is looked up in every project on the machine, and it is an error (with a
# message that says what to set) when more than one project has one. DOCKER overrides the command ("sudo docker" on the VMs).

_l3mon_find() { # KIND LABEL-KEY KEY
  local kind="$1" label="$2" key="$3" out count
  local filters=(--filter "label=com.docker.compose.${label}=${key}")
  [[ -n "${COMPOSE_PROJECT_NAME:-}" ]] && filters+=(--filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME}")
  # ${DOCKER:-docker} is deliberately unquoted: it may be "sudo docker"
  # shellcheck disable=SC2086
  case "$kind" in
    container) out="$(MSYS_NO_PATHCONV=1 ${DOCKER:-docker} ps -a "${filters[@]}" --format '{{.Names}}')" ;;
    network) out="$(MSYS_NO_PATHCONV=1 ${DOCKER:-docker} network ls "${filters[@]}" --format '{{.Name}}')" ;;
    volume) out="$(MSYS_NO_PATHCONV=1 ${DOCKER:-docker} volume ls "${filters[@]}" --format '{{.Name}}')" ;;
    *) echo "compose-names: unknown kind '$kind'" >&2; return 2 ;;
  esac || return 1
  out="$(tr -d '\r' <<<"$out" | sed '/^$/d')"
  if [[ -z "$out" ]]; then
    echo "compose-names: no $kind of the compose ${label} '${key}'${COMPOSE_PROJECT_NAME:+ in the project '$COMPOSE_PROJECT_NAME'} is there (is the stack up?)" >&2
    return 1
  fi
  count="$(wc -l <<<"$out")"
  if [[ "$count" -gt 1 && -z "${COMPOSE_PROJECT_NAME:-}" ]]; then
    echo "compose-names: more than one $kind is a '${key}' (${out//$'\n'/, }); set COMPOSE_PROJECT_NAME to the project you mean" >&2
    return 1
  fi
  head -n 1 <<<"$out"
}

l3mon_container() { _l3mon_find container service "$1"; }
l3mon_network() { _l3mon_find network network "$1"; }
l3mon_volume() { _l3mon_find volume volume "$1"; }

l3mon_project_of() {
  # shellcheck disable=SC2086
  MSYS_NO_PATHCONV=1 ${DOCKER:-docker} inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$1" | tr -d '\r'
}
