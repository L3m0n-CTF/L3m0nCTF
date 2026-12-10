import hashlib
import io
import json
from types import SimpleNamespace
from unittest.mock import patch
from zipfile import ZipFile

import pytest
from flask import Flask

from CTFd.plugins.l3mon_dynamic_manager import storage
from CTFd.plugins.l3mon_dynamic_manager.models import CODES


def archive(files):
    stream = io.BytesIO()
    with ZipFile(stream, "w") as z:
        for name, value in files.items():
            z.writestr(name, value)
    stream.seek(0)
    return stream


@pytest.fixture
def fixture():
    manifest = {"version": 1, "release": "test", "challenge_id": 3, "variants": []}
    files, roster = {}, []
    for i, code in enumerate(CODES):
        team_id = 2400 - i
        data = archive({"note.txt": code}).getvalue()
        path = f"files/{code}.zip"
        files[path] = data
        roster.append(SimpleNamespace(code=code, team_id=team_id))
        manifest["variants"].append(dict(team_code=code, ctfd_team_id=team_id, verified=True, path=path,
                                        size=len(data), sha256=hashlib.sha256(data).hexdigest(), flag="test_" + code))
    app = Flask(__name__)
    app.secret_key = "temporary-test-key"
    with app.app_context(), patch.object(storage, "Assignment") as assignments:
        assignments.query.all.return_value = roster
        yield manifest, files


@pytest.mark.parametrize("field,value,reason", [
    ("team_code", "LFT001", "unmapped"),
    ("ctfd_team_id", 1, "team ID"),
    ("verified", False, "verification"),
    ("size", 1, "size"),
    ("sha256", "0" * 64, "Hash mismatch"),
    ("flag", "test_LTF002", "repeated flag"),
])
def test_bad_variant_fails_before_publication(fixture, tmp_path, field, value, reason):
    manifest, files = fixture
    manifest["variants"][0][field] = value
    files["manifest.json"] = json.dumps(manifest)
    with ZipFile(archive(files)) as incoming, pytest.raises(ValueError, match=reason):
        storage.unpack(incoming, tmp_path, 3)


def test_incomplete_roster_is_rejected(fixture, tmp_path):
    manifest, files = fixture
    manifest["variants"].pop()
    files["manifest.json"] = json.dumps(manifest)
    with ZipFile(archive(files)) as incoming, pytest.raises(ValueError, match="101"):
        storage.unpack(incoming, tmp_path, 3)


def test_duplicate_manifest_key_rejected():
    with pytest.raises(ValueError, match="Duplicate"):
        json.loads('{"version":1,"version":2}', object_pairs_hook=storage.unique_fields)
