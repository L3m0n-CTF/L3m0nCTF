#!/usr/bin/env python3
"""Exercise every synthetic team on an empty, local finals rehearsal stack."""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from load_probe import NONCE, Http, Numbers, preflight, setup, sign_in


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:18142")
    parser.add_argument("--teams", type=int, default=120)
    parser.add_argument("--admin", default="tifac-core-admin")
    parser.add_argument("--password-file", type=Path, default=Path(".secrets/PRESET_ADMIN_PASSWORD"))
    args = parser.parse_args()
    if urlsplit(args.url).hostname != "127.0.0.1":
        parser.error("Use an isolated local rehearsal stack at 127.0.0.1")
    if not 1 <= args.teams <= 500:
        parser.error("Choose 1–500 teams")

    admin = Http(args.url)
    password = args.password_file.read_text(encoding="utf-8").strip()
    status, _, _ = admin.call("POST", "/login", form={
        "name": args.admin, "password": password, "nonce": admin.page_nonce("/login"),
    })
    admin.nonce = admin.page_nonce("/admin/config")
    if status != 302 or not admin.nonce:
        raise SystemExit("Organiser login failed")

    def log(message):
        print(message, flush=True)

    settings = SimpleNamespace(base=args.url, prefix="zzfinals", players=args.teams, team_size=1,
                               programmes=24, max_other_accounts=1)
    preflight(settings, admin, log)
    status, teams = admin.json("GET", "/api/v1/teams")
    if status != 200 or teams["data"]:
        raise SystemExit("Use a fresh rehearsal database with no registered teams")
    ids, flags, players = setup(settings, admin, log)
    sessions = sign_in(settings, players, log)
    numbers = Numbers()

    def exercise(index):
        player = sessions[index]
        status, body, duration = player.call("GET", "/board")
        match = NONCE.search(body.decode("utf-8", "replace"))
        player.nonce = next((part for part in match.groups() if part), None) if match else None
        numbers.add("board page", status, duration, good=(200,) if player.nonce else ())
        for label, path in (
            ("board", "/api/v1/l3mon/board"), ("guide", "/guide"),
            ("ticks", "/api/v1/l3mon/ticks"), ("scoreboard", "/api/v1/l3mon/scoreboard"),
        ):
            status, body, duration = player.call("GET", path)
            numbers.add(label, status, duration, body=body)
        challenge_id = ids[index % len(ids)]
        for label, value, expected in (
            ("wrong flag", "rehearsal-incorrect", "incorrect"),
            ("correct flag", flags[challenge_id], "correct"),
        ):
            status, body, duration = player.call("POST", "/api/v1/challenges/attempt", body={
                "challenge_id": challenge_id, "submission": value,
            })
            try:
                accepted = json.loads(body).get("data", {}).get("status") == expected
            except ValueError:
                accepted = False
            numbers.add(label, status, duration, good=(200,) if accepted else (), body=body)

    with ThreadPoolExecutor(max_workers=args.teams) as workers:
        list(workers.map(exercise, range(args.teams)))

    report = numbers.report()
    status, board = admin.json("GET", "/api/v1/scoreboard")
    expected = {f"{settings.prefix}-team-{i}" for i in range(args.teams)}
    scored = {row["name"] for row in board.get("data", []) if row["score"] > 0} if status == 200 else set()
    result = {"teams": args.teams, "teams_scored": len(scored & expected), "endpoints": report}
    print(json.dumps(result, indent=2), flush=True)
    for label, sample in numbers.samples.items():
        print(f"{label}: {sample!r}")
    if not expected <= scored or any(row["errors"] for row in report.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
