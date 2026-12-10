#!/usr/bin/env python3
"""Check the harmless demo-web fixture through a local finals rehearsal stack."""

import argparse
import secrets
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from quickstart_check import Browser, data_of


def request(browser, method, path, body=None, expected=200):
    status, raw, _ = browser.call(method, path, body)
    if status != expected:
        result = data_of(raw)
        raise RuntimeError(f"{method} {path} returned {status}: {result.get('error', '')} {result.get('message', '')}")
    return data_of(raw).get("data")


def check_fixture(router, host, up=True):
    for _ in range(30):
        try:
            with urlopen(Request(router + "/flag", headers={"Host": host}), timeout=2) as response:
                if up:
                    return response.read().decode().strip()
        except HTTPError as error:
            if not up and error.code in (404, 410):
                return
        except (URLError, TimeoutError):
            pass
        time.sleep(1)
    raise RuntimeError("The router did not report the expected instance state")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:18144")
    parser.add_argument("--router", default="http://127.0.0.1:18143")
    parser.add_argument("--admin", default="tifac-core-admin")
    parser.add_argument("--password-file", type=Path, default=Path(".secrets/PRESET_ADMIN_PASSWORD"))
    args = parser.parse_args()
    if any(urlsplit(url).hostname != "127.0.0.1" for url in (args.url, args.router)):
        parser.error("Use a separate local rehearsal platform and router on 127.0.0.1")

    admin = Browser(args.url)
    if admin.sign_in(args.admin, args.password_file.read_text(encoding="utf-8").strip()) != 302:
        raise RuntimeError("Organiser login failed")
    admin.nonce = admin.page_nonce("/admin/config")
    if not admin.nonce or request(admin, "GET", "/api/v1/teams"):
        raise RuntimeError("Use an empty rehearsal database")

    challenge = request(admin, "POST", "/api/v1/challenges", {
        "name": "Demo web fixture", "category": "Rehearsal", "description": "Instance lifecycle check",
        "value": 100, "state": "visible", "type": "standard",
    })["id"]
    request(admin, "POST", "/api/v1/flags", {"challenge_id": challenge, "type": "l3mon_dynamic", "content": "", "data": ""})
    root = "/api/v1/l3mon"
    release = root + "/admin/release"
    request(admin, "PUT", root + "/admin/programmes", {
        "channels": [{"slug": "demo-rehearsal", "name": "Demo rehearsal", "position": 1}],
        "programmes": [{"challenge_id": challenge, "channel": "demo-rehearsal", "cell": 0, "number": 201,
                        "slug": "demo-web", "delivery": "live_single"}],
    })
    channel, = request(admin, "GET", release)["channels"]
    programme, = channel["programmes"]
    request(admin, "PUT", release, {"changes": [
        {"kind": "channel", "id": channel["id"], "mode": "release"},
        {"kind": "programme", "id": programme["id"], "mode": "release"},
    ]})

    players = []
    for name in ("demo-a", "demo-b"):
        team = request(admin, "POST", "/api/v1/teams", {
            "name": name, "email": f"{name}-team@example.invalid", "password": secrets.token_urlsafe(16),
        })["id"]
        password = secrets.token_urlsafe(16)
        player_id = request(admin, "POST", "/api/v1/users", {
            "name": name, "email": f"{name}@example.invalid", "password": password, "verified": True, "type": "user",
        })["id"]
        request(admin, "POST", f"/api/v1/teams/{team}/members", {"user_id": player_id})
        player = Browser(args.url)
        assert player.sign_in(name, password) == 302
        player.nonce = player.page_nonce("/board")
        players.append(player)

    instances = root + "/instances"
    start = {"challenge_id": challenge}
    addresses = []
    started = []
    try:
        for player in players:
            result = request(player, "POST", instances, start, expected=201)
            started.append(player)
            assert result["state"] == "running" and result["protocol"] == "http"
            assert request(player, "POST", instances, start)["url"] == result["url"]
            addresses.append(urlsplit(result["url"]).netloc)
        assert addresses[0] != addresses[1]
        flags = [check_fixture(args.router, address) for address in addresses]
        assert flags[0] != flags[1]
        for player, own, other in zip(players, flags, reversed(flags)):
            for submission, expected in ((other, "incorrect"), (own, "correct")):
                answer = request(player, "POST", "/api/v1/challenges/attempt", {
                    "challenge_id": challenge, "submission": submission,
                })
                assert answer["status"] == expected
    finally:
        for player in started:
            request(player, "DELETE", f"{instances}/{challenge}")
    for address in addresses:
        check_fixture(args.router, address, up=False)
    print("PASS: two routed instances, idempotent start, team-specific flags, scoring and stop")


if __name__ == "__main__":
    main()
