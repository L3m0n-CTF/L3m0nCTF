"""Read organizer packages into the private persistent volume. Never extract member paths."""
import fcntl
import hashlib
import hmac
import json
import os
import re
import shutil
import stat
import uuid
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED, ZIP_STORED

from flask import current_app
from CTFd.models import db
from .models import Artifact, Assignment, Batch

MIB = 1024 * 1024
FILE_LIMIT = 64 * MIB
BATCH_LIMIT = 512 * MIB


def root():
    path = Path(os.environ.get("LTF_PRIVATE_DIR", "/data/personalized"))
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def digest(flag):
    key = current_app.secret_key
    if isinstance(key, str):
        key = key.encode()
    return hmac.new(key, b"ltf-static-v1\0" + flag.encode(), hashlib.sha256).hexdigest()


def safe_members(archive, limit, count):
    items = archive.infolist()
    if len(items) > count or sum(i.file_size for i in items) > limit:
        raise ValueError("Archive exceeds the unpacked size or file count limit.")
    seen = set()
    for item in items:
        path = PurePosixPath(item.filename)
        kind = stat.S_IFMT(item.external_attr >> 16)
        if (path.is_absolute() or ".." in path.parts or "\\" in item.filename or ":" in item.filename
                or item.filename in seen or kind not in (0, stat.S_IFREG, stat.S_IFDIR)
                or item.compress_type not in (ZIP_DEFLATED, ZIP_STORED) or item.flag_bits & 1):
            raise ValueError("Unsafe, duplicate, encrypted or unsupported ZIP member.")
        seen.add(item.filename)
    return {i.filename for i in items if not i.is_dir()}


def hash_file(path):
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(MIB), b""):
            sha.update(chunk)
    return sha.hexdigest()


def unique_fields(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON field in manifest.")
    return result


def unpack(archive, directory, challenge_id):
    members = safe_members(archive, BATCH_LIMIT, 310)
    if "manifest.json" not in members or archive.getinfo("manifest.json").file_size > MIB:
        raise ValueError("Missing or oversized manifest.json.")
    manifest = json.loads(archive.read("manifest.json"), object_pairs_hook=unique_fields)
    if (not isinstance(manifest, dict) or type(manifest.get("version")) is not int or manifest["version"] != 1
            or type(manifest.get("challenge_id")) is not int or manifest["challenge_id"] != challenge_id):
        raise ValueError("The manifest version or challenge ID does not match.")
    release = manifest.get("release")
    if not isinstance(release, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", release):
        raise ValueError("Use a short release name containing letters, digits, dots, underscores or hyphens.")
    rows = manifest.get("variants")
    roster = {r.code: r.team_id for r in Assignment.query.all()}
    mode = manifest.get("assignment", "mapped")
    if mode not in ("random", "mapped"):
        raise ValueError("Unknown assignment mode.")
    pooled = mode == "random"
    if pooled and (not isinstance(rows, list) or not 1 <= len(rows) <= 110):
        raise ValueError("Supply between 1 and 110 verified pool variants.")
    if not pooled and (not roster or not isinstance(rows, list) or len(rows) != len(roster)):
        raise ValueError(f"Confirm the roster and supply one verified variant per mapped team ({len(roster)}).")
    codes, flags, hashes, result = set(), set(), set(), []
    expanded = 0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid variant entry.")
        code = row.get("slot" if pooled else "team_code")
        if not isinstance(code, str) or not re.fullmatch(r"[A-Z0-9_-]{1,6}", code) or code in codes or (not pooled and code not in roster):
            raise ValueError("Missing, duplicated or unmapped team code.")
        filename = f"files/{code}.zip"
        team_id = None if pooled else roster[code]
        invalid_owner = ("ctfd_team_id" in row or "team_code" in row) if pooled else (
            type(row.get("ctfd_team_id")) is not int or row["ctfd_team_id"] != team_id)
        if (invalid_owner
                or row.get("verified") is not True or row.get("path") != filename or filename not in members):
            raise ValueError(f"Check the team ID, verification result and file path for {code}.")
        flag = row.get("flag")
        if not isinstance(flag, str) or not 1 <= len(flag) <= 512 or flag != flag.strip():
            raise ValueError(f"Invalid private flag for {code}.")
        token = digest(flag)
        info = archive.getinfo(filename)
        if info.file_size > FILE_LIMIT or type(row.get("size")) is not int or info.file_size != row["size"]:
            raise ValueError(f"Incorrect or oversized file for {code}.")
        target = directory / f"{code}.zip"
        with archive.open(info) as src, target.open("xb") as out:
            shutil.copyfileobj(src, out, MIB)
        sha = hash_file(target)
        if sha != row.get("sha256") or sha in hashes or token in flags:
            raise ValueError(f"Hash mismatch, repeated file or repeated flag at {code}.")
        with ZipFile(target) as variant:
            expanded += sum(item.file_size for item in variant.infolist())
            if expanded > BATCH_LIMIT * 4:
                raise ValueError("Batch exceeds the combined player ZIP expansion limit.")
            if not safe_members(variant, FILE_LIMIT * 4, 2048) or variant.testzip() is not None:
                raise ValueError(f"Invalid player ZIP for {code}.")
        flags.add(token)
        hashes.add(sha)
        codes.add(code)
        result.append(Artifact(code=code, team_id=team_id, size=info.file_size, sha256=sha, flag_digest=token))
    if members != {"manifest.json"} | {f"files/{code}.zip" for code in codes}:
        raise ValueError("The package contains undeclared files.")
    return release, result, pooled


def stage(stream, challenge_id):
    base = root()
    with (base / ".import.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with TemporaryDirectory(dir=base) as tmp:
            work = Path(tmp) / "files"
            work.mkdir(mode=0o700)
            try:
                with ZipFile(stream) as archive:
                    used = sum(p.stat().st_size for p in base.glob("*/*.zip"))
                    quota = int(os.environ.get("LTF_STORAGE_QUOTA_MIB", "8192")) * MIB
                    if used + sum(i.file_size for i in archive.infolist()) > quota:
                        raise ValueError("Private artifact quota exceeded.")
                    release, rows, pooled = unpack(archive, work, challenge_id)
            except (BadZipFile, UnicodeError, RuntimeError, RecursionError) as exc:
                raise ValueError("Unreadable ZIP or manifest.") from exc
            if Batch.query.filter_by(challenge_id=challenge_id, release=release).first():
                raise ValueError("This release already exists. Select it in the dashboard.")
            batch = Batch(challenge_id=challenge_id, release=release, pooled=pooled, directory=uuid.uuid4().hex)
            db.session.add(batch)
            db.session.flush()
            for row in rows:
                row.batch_id = batch.id
            db.session.add_all(rows)
            db.session.flush()
            final = base / batch.directory
            work.rename(final)
            # A lost commit acknowledgement can leave a private unused directory.
            # Never delete published bytes on an ambiguous database outcome.
            db.session.commit()
            return batch


def verify(batch):
    rows = Artifact.query.filter_by(batch_id=batch.id).all()
    roster = {r.code: r.team_id for r in Assignment.query.all()}
    if not batch.pooled and (len(rows) != len(roster) or any(roster.get(r.code) != r.team_id for r in rows)):
        raise ValueError("A roster assignment is missing or has changed.")
    for row in rows:
        file = root() / batch.directory / f"{row.code}.zip"
        if not file.is_file() or hash_file(file) != row.sha256:
            raise ValueError(f"The stored file for {row.code} is missing or has changed.")
