"""Rehearse personalized downloads and scoring on a disposable local finals stack."""
import argparse
import csv
import hashlib
import io
import json
import re
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request
from zipfile import ZipFile

from finals_instance_check import request
from quickstart_check import Browser

MANAGER = "/admin/dynamic-challenges"
CODES = [f"LTF{i:03}" for i in range(1, 102)]


def multipart(browser, path, fields, file_field, filename, content):
    boundary = secrets.token_hex(20)
    data = bytearray()
    for key, value in {**fields, "nonce": browser.nonce}.items():
        data.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    data.extend(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n\r\n'.encode())
    data.extend(content + f"\r\n--{boundary}--\r\n".encode())
    req = Request(browser.base + path, data=bytes(data), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with browser.opener.open(req, timeout=120) as resp:
            return resp.status, resp.read()
    except HTTPError as exc:
        return exc.code, exc.read()


def zip_bytes(files):
    result = io.BytesIO()
    with ZipFile(result, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return result.getvalue()


def package(challenge_id, teams, release):
    variants, entries, answers = {}, [], {}
    for code, team in teams.items():
        flag = "L3m0n" + "{" + secrets.token_hex(16) + "}"
        filename = f"files/{code}.zip"
        payload = zip_bytes({"welcome.txt": f"{code}\n{flag}\n"})
        variants[filename] = payload
        with ZipFile(io.BytesIO(payload)) as own:
            assert own.read("welcome.txt").decode().splitlines() == [code, flag]
        sha = hashlib.sha256(payload).hexdigest()
        answers[code] = (sha, flag)
        entries.append(dict(team_code=code, ctfd_team_id=team, verified=True, path=filename,
                            size=len(payload), sha256=sha, flag=flag))
    variants["manifest.json"] = json.dumps(dict(version=1, release=release, challenge_id=challenge_id, variants=entries))
    return zip_bytes(variants), answers


def provision(admin, names):
    old = request(admin, "GET", "/api/v1/teams?view=admin")
    if any(not t["name"].startswith("check-") for t in old):
        raise RuntimeError("Use a disposable stack with only optional quickstart rehearsal teams.")
    teams, credentials = {}, {}
    # Reverse creation order to catch code that treats the slot number as the database ID.
    for code in reversed(CODES):
        name = f"rehearsal-{code}"
        password = secrets.token_urlsafe(18)
        team = request(admin, "POST", "/api/v1/teams", dict(name=names[code], password=secrets.token_urlsafe(18),
                       email=f"team-{code}@example.invalid"))["id"]
        user = request(admin, "POST", "/api/v1/users", dict(name=name, password=password, verified=True,
                       type="user", email=f"user-{code}@example.invalid"))["id"]
        request(admin, "POST", f"/api/v1/teams/{team}/members", {"user_id": user})
        teams[code], credentials[code] = team, (name, password)
    return teams, credentials


def bind(admin, teams, names):
    roster = io.StringIO(newline="")
    writer = csv.writer(roster)
    writer.writerow(("Team Name", "Team ID"))
    writer.writerows((names[code], code) for code in CODES)
    status, page = multipart(admin, MANAGER + "/roster", {}, "roster", "teams.csv", roster.getvalue().encode())
    assert status == 200, ("preview", status)
    token = re.search(rb'name="preview" value="([^"]+)"', page)[1].decode()
    assert admin.call("POST", MANAGER + "/roster/confirm", form={"nonce": admin.nonce, "preview": token})[0] == 302
    status, raw, _ = admin.call("GET", MANAGER + "/roster.csv")
    assert status == 200
    assert {r["team_code"]: int(r["ctfd_team_id"]) for r in csv.DictReader(io.StringIO(raw.decode()))} == teams


def create_challenges(admin):
    ids = []
    for i in range(3):
        ids.append(request(admin, "POST", "/api/v1/challenges", dict(name=f"Team files {i+1}", category="Files",
                   value=50, state="visible", type="ltf_personalized", description="Download your team file."))["id"])
    root = "/api/v1/l3mon/admin"
    request(admin, "PUT", root + "/programmes", {
        "channels": [{"slug": "ltf-files", "name": "Team files", "position": 15}],
        "programmes": [dict(challenge_id=cid, channel="ltf-files", cell=i, number=601+i,
                            slug=f"ltf-files-{i}", delivery="static_per_participant") for i, cid in enumerate(ids)]})
    channel = next(row for row in request(admin, "GET", root + "/release")["channels"] if row["slug"] == "ltf-files")
    request(admin, "PUT", root + "/release", {"changes": [
        dict(kind="channel", id=channel["id"], mode="release"),
        *[dict(kind="programme", id=p["id"], mode="release") for p in channel["programmes"]]]})
    return ids


def stage_publish(admin, cid, teams, release, previous=0):
    bundle, answers = package(cid, teams, release)
    status, _ = multipart(admin, MANAGER + "/batches", {"challenge_id": cid}, "batch", "batch.zip", bundle)
    assert status == 302, ("stage", cid, status)
    page = admin.call("GET", MANAGER)[1]
    match = re.search(rb"/batches/(\d+)/publish", page)
    batch = int(match[1])
    change(admin, batch, "publish", previous)
    return batch, answers


def change(admin, batch, action, previous):
    status = admin.call("POST", f"{MANAGER}/batches/{batch}/{action}", form={
        "expected": previous, "nonce": admin.nonce})[0]
    assert status == 302, (action, status)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:18144")
    parser.add_argument("--password-file", type=Path, default=Path(".secrets/PRESET_ADMIN_PASSWORD"))
    parser.add_argument("--roster-csv", type=Path, help="Private UTF-8 roster for a local rehearsal")
    args = parser.parse_args()
    if urlsplit(args.url).hostname != "127.0.0.1":
        parser.error("Use a disposable loopback deployment.")
    admin = Browser(args.url)
    assert admin.sign_in("tifac-core-admin", args.password_file.read_text().strip()) == 302
    admin.nonce = admin.page_nonce("/admin/config")
    assert admin.call("GET", MANAGER)[0] == 200
    names = {code: f"rehearsal-{code}" for code in CODES}
    if args.roster_csv:
        with args.roster_csv.open(encoding="utf-8-sig", newline="") as csv_file:
            records = list(csv.DictReader(csv_file))
        names = {row["Team ID"].strip(): row["Team Name"].strip() for row in records}
        if len(records) != len(CODES) or set(names) != set(CODES) or len(set(names.values())) != len(CODES):
            parser.error("Expected the 101 unique roster codes and team names.")
    teams, credentials = provision(admin, names)
    bind(admin, teams, names)
    print("101 roster matches confirmed through the organizer preview and CSV export.", flush=True)
    ids = create_challenges(admin)
    packs = {cid: stage_publish(admin, cid, teams, "rehearsal-1") for cid in ids}
    players = {}
    for code in CODES:
        player = Browser(args.url)
        for _ in range(8):
            status = player.sign_in(*credentials[code])
            if status != 429:
                break
            time.sleep(3)
        assert status == 302, (code, "login", status)
        player.nonce = player.page_nonce("/board")
        players[code] = player
        time.sleep(0.55)
    print("101 independent player sessions ready.", flush=True)
    cid = ids[0]
    first = players[CODES[0]]
    path = f"/dynamic-files/{cid}/download"
    assert Browser(args.url).call("GET", path)[0] != 200
    assert first.call("GET", MANAGER)[0] != 200
    assert first.call("GET", "/board/ltf-files-0")[1].find(path.encode()) >= 0
    old, old_answers = packs[cid]
    report = json.loads(admin.call("GET", f"{MANAGER}/batches/{old}/report")[1])
    assert report["active"] and {v["team_code"]: v["sha256"] for v in report["variants"]} == {
        code: answer[0] for code, answer in old_answers.items()}
    assert first.call("GET", f"{MANAGER}/batches/{old}/report")[0] != 200
    bad_status, _ = multipart(admin, MANAGER + "/batches", {"challenge_id": cid}, "batch",
                              "incomplete.zip", zip_bytes({"manifest.json": "{}"}))
    assert bad_status == 400
    second, replacement = stage_publish(admin, cid, teams, "rehearsal-2", old)
    assert hashlib.sha256(first.call("GET", path)[1]).hexdigest() == replacement[CODES[0]][0]
    change(admin, old, "publish", second)
    assert hashlib.sha256(first.call("GET", path)[1]).hexdigest() == old_answers[CODES[0]][0]
    change(admin, old, "withdraw", old)
    assert first.call("GET", path)[0] == 404
    change(admin, old, "publish", 0)
    for cid in ids:
        _, answers = packs[cid]
        def play(i):
            code, other = CODES[i], CODES[(i+1) % len(CODES)]
            player = players[code]
            # A client-supplied team ID or filename cannot select another team's bytes.
            status, body, headers = player.call("GET", f"/dynamic-files/{cid}/download?team_id={teams[other]}&file={other}.zip")
            assert (status, hashlib.sha256(body).hexdigest()) == (200, answers[code][0]), (cid, code, "file")
            assert "no-store" in headers["Cache-Control"] and "private" in headers["Cache-Control"]
            with ZipFile(io.BytesIO(body)) as artifact:
                label, flag = artifact.read("welcome.txt").decode().splitlines()
            assert (label, flag) == (code, answers[code][1])
            for submitted, expected in ((answers[other][1], "incorrect"), (flag, "correct"), (flag, "already_solved")):
                result = request(player, "POST", "/api/v1/challenges/attempt", {"challenge_id": cid, "submission": submitted})
                assert result["status"] == expected, (cid, code, expected, result["status"])
        with ThreadPoolExecutor(max_workers=32) as pool:
            list(pool.map(play, range(len(CODES))))
        print(f"Challenge {cid}: 101 private ZIP hashes, wrong-team rejections, own solves and duplicate checks passed.", flush=True)
    standings = request(admin, "GET", "/api/v1/scoreboard")
    assert {r["name"] for r in standings if r["score"] == 250} >= set(names.values())
    print("All 101 teams scored 150 challenge points plus the 100-point channel bonus.", flush=True)
    # Check every recorded reuse alert through the organizer's paginated view.
    found = set()
    for page in range(1, 8):
        status, content, _ = admin.call("GET", f"{MANAGER}?state=new&page={page}")
        assert status == 200
        found.update(re.findall(rb"/alerts/(\d+)\.json", content))
    assert len(found) == len(CODES) * len(ids)
    sample = int(next(iter(found)))
    evidence = json.loads(admin.call("GET", f"{MANAGER}/alerts/{sample}.json")[1])
    assert evidence["owner"] != evidence["team"] and evidence["challenge_id"] in ids
    print("303 organizer-only flag reuse incidents verified.", flush=True)


if __name__ == "__main__":
    main()
