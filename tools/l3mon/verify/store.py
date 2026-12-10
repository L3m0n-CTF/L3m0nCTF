"""The credentials database: one SQLite file, one table, and the database itself refuses a record of the wrong shape.

What each category shows is fixed by the organisers (the overview of 26 Nov 2026) and enforced here by CHECK constraints, so no tool or hand edit
can store, say, a winner without a rank or an organiser with a studio:

    ORG  Event Name "L3m0n CTF 2026"             Role "Organizer"    Name                                Issue Date
    PAR  Event Name "L3m0n CTF 2026 Qualifiers"  Role "Participant"  Username, Studio Name                Issue Date
    ACH  Event Name "L3m0n CTF 2026 Finals"      Role "Winner"       Username, Studio Name, Studio Rank 1-5   Issue Date
    APP  Event Name "L3m0n CTF 2026 Finals"      Role "Participant"  Username, Studio Name, Studio Rank 6+    Issue Date

`id`, `verify_code`, `source_ref` and the status fields are never shown as fields. A code is never deleted: it is `withdrawn` (with a private
reason) or `replaced` by a newer code of the same person (a qualifier who reached the finals keeps one code, the finals one).
"""
from __future__ import annotations

import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import codes

SCHEMA_VERSION = "3"  # 3 (10 Dec 2026): the top FIVE studios are winners (ACH ranks 1-5, APP 6+; it was 1-3 and 4+).
#                       2 (27 Nov 2026): organiser suffixes may hold any capital letter or digit. `upgrade()` brings a 2 to a 3.

_ORG_CLASS = f"[{codes.ORG_ALPHABET}]"
_GEN_CLASS = f"[{codes.ALPHABET}]"

EVENT = {"ORG": "L3m0n CTF 2026", "PAR": "L3m0n CTF 2026 Qualifiers", "ACH": "L3m0n CTF 2026 Finals", "APP": "L3m0n CTF 2026 Finals"}
ROLE = {"ORG": "Organizer", "PAR": "Participant", "ACH": "Winner", "APP": "Participant"}

_META = """
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""
_TABLE = f"""
CREATE TABLE IF NOT EXISTS credentials (
  id               INTEGER PRIMARY KEY,
  verify_code      TEXT NOT NULL UNIQUE,
  category         TEXT NOT NULL CHECK (category IN ('ORG','PAR','ACH','APP')),
  event_name       TEXT NOT NULL,
  role             TEXT NOT NULL,
  name             TEXT,
  username         TEXT,
  studio_name      TEXT,
  studio_rank      INTEGER,
  issue_date       TEXT NOT NULL CHECK (issue_date GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]-[0-3][0-9]' AND date(issue_date) IS issue_date),
  status           TEXT NOT NULL DEFAULT 'valid' CHECK (status IN ('valid','withdrawn','replaced')),
  withdrawn_reason TEXT,
  replaced_by      TEXT REFERENCES credentials(verify_code),
  source_ref       TEXT NOT NULL,
  -- an organiser's suffix may be any five capitals or digits (permanent codes given before the tool existed); every other suffix is made by the tool
  CHECK (CASE WHEN category = 'ORG'
              THEN verify_code GLOB '{codes.PREFIX}-ORG-{_ORG_CLASS * codes.SUFFIX_LEN}'
              ELSE verify_code GLOB '{codes.PREFIX}-' || category || '-{_GEN_CLASS * codes.SUFFIX_LEN}' END),
  CHECK ((status = 'replaced') = (replaced_by IS NOT NULL)),
  CHECK ((status = 'withdrawn') = (withdrawn_reason IS NOT NULL)),
  -- coalesce(..., 0): in SQL a test on a missing value is "unknown", and a CHECK lets "unknown" pass; here it counts as a failure
  CHECK (coalesce(
    (category = 'ORG' AND event_name = '{EVENT["ORG"]}' AND role = '{ROLE["ORG"]}'
       AND trim(name, ' ' || char(9, 10, 13)) <> '' AND username IS NULL AND studio_name IS NULL AND studio_rank IS NULL) OR
    (category = 'PAR' AND event_name = '{EVENT["PAR"]}' AND role = '{ROLE["PAR"]}'
       AND name IS NULL AND trim(username, ' ' || char(9, 10, 13)) <> '' AND trim(studio_name, ' ' || char(9, 10, 13)) <> '' AND studio_rank IS NULL) OR
    (category = 'ACH' AND event_name = '{EVENT["ACH"]}' AND role = '{ROLE["ACH"]}'
       AND name IS NULL AND trim(username, ' ' || char(9, 10, 13)) <> '' AND trim(studio_name, ' ' || char(9, 10, 13)) <> '' AND typeof(studio_rank) = 'integer' AND studio_rank BETWEEN 1 AND {codes.WINNER_PLACES}) OR
    (category = 'APP' AND event_name = '{EVENT["APP"]}' AND role = '{ROLE["APP"]}'
       AND name IS NULL AND trim(username, ' ' || char(9, 10, 13)) <> '' AND trim(studio_name, ' ' || char(9, 10, 13)) <> '' AND typeof(studio_rank) = 'integer' AND studio_rank > {codes.WINNER_PLACES}),
    0)
  )
);
"""
_INDEX_SQL = (
    "CREATE UNIQUE INDEX IF NOT EXISTS credentials_person ON credentials (category, source_ref) WHERE status = 'valid'",
    f"CREATE UNIQUE INDEX IF NOT EXISTS credentials_suffix ON credentials (substr(verify_code, {len(codes.PREFIX) + 6}))",
)
# the five characters are unique across every category; one VALID code per person and category (a withdrawn code may be re-issued with --reissue)
_INDEXES = "\n" + ";\n".join(_INDEX_SQL) + ";\n"
SCHEMA = _META + _TABLE + _INDEXES


class StoreError(Exception):
    pass


@dataclass
class Credential:
    verify_code: str
    category: str
    issue_date: str
    source_ref: str
    name: str | None = None
    username: str | None = None
    studio_name: str | None = None
    studio_rank: int | None = None
    status: str = "valid"
    withdrawn_reason: str | None = None
    replaced_by: str | None = None
    id: int | None = None
    event_name: str = field(default="")
    role: str = field(default="")

    def __post_init__(self):
        self.event_name = self.event_name or EVENT.get(self.category, "")
        self.role = self.role or ROLE.get(self.category, "")

    @property
    def suffix(self) -> str:
        return self.verify_code.rsplit("-", 1)[-1]

    def shown(self) -> list[tuple[str, str]]:
        """The fields a visitor sees, in the agreed order (labels exactly as in the overview)."""
        out = [("Event Name", self.event_name), ("Role", self.role)]
        if self.category == "ORG":
            out.append(("Name", self.name or ""))
        else:
            out += [("Username", self.username or ""), ("Studio Name", self.studio_name or "")]
            if self.category in ("ACH", "APP"):
                out.append(("Studio Rank", codes.ordinal(self.studio_rank)))
        out.append(("Issue Date", self.issue_date))
        return out


COLUMNS = ("id", "verify_code", "category", "event_name", "role", "name", "username", "studio_name", "studio_rank", "issue_date",
           "status", "withdrawn_reason", "replaced_by", "source_ref")


def connect(path: Path, create: bool = False) -> sqlite3.Connection:
    path = Path(path)
    if not create and not path.is_file():
        raise StoreError(f"no credentials database at {path} (make one with: python -m l3mon verify init {path})")
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(path))
    except sqlite3.Error as exc:
        raise StoreError(f"cannot open {path}: {exc}") from None
    try:
        conn.isolation_level = None  # autocommit; a multi-record change opens its own BEGIN ... COMMIT (issue.issue)
        conn.execute("PRAGMA foreign_keys = ON")
        if create:
            conn.executescript(SCHEMA)
            conn.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('schema', ?)", (SCHEMA_VERSION,))
        version = conn.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
    except sqlite3.Error:
        version = None
    if version and version[0] == "2":
        conn.close()
        raise StoreError(f"{path} is a schema 2 database (winners were ranks 1-3). Bring it up to date once with: python -m l3mon verify upgrade {path} "
                         "(it keeps a copy of the old file; nothing was changed now)")
    if not version or version[0] != SCHEMA_VERSION:
        conn.close()
        raise StoreError(f"{path} is not a credentials database of schema {SCHEMA_VERSION} (nothing in it was changed)")
    return conn


# ------------------------------------------------------------------ schema 2 -> 3 (10 Dec 2026: five winning places instead of three)

_V2_RANKS = ((f"studio_rank BETWEEN 1 AND {codes.WINNER_PLACES}", "studio_rank BETWEEN 1 AND 3"), (f"studio_rank > {codes.WINNER_PLACES}", "studio_rank >= 4"))
_KNOWN_OBJECTS = {"meta", "credentials", "credentials_person", "credentials_suffix"}


def _squash(sql: str) -> str:
    """A CREATE TABLE as one line, without IF NOT EXISTS: how a stored table is compared with the one the tool would make."""
    return re.sub(r"\s+", " ", sql.replace("IF NOT EXISTS ", "")).strip().rstrip(";").strip()


def upgrade(path) -> str:
    """Bring a schema 2 database (winners were ranks 1-3) to schema 3 (winners are ranks 1-5). A CHECK cannot be altered in SQLite, so the table is made again
    with the new rules and every record is copied across with its id, status and links unchanged. Done only when:
      * the stored table is EXACTLY the schema 2 table (nobody edited it by hand) and holds nothing but the two indexes and `meta` next to it;
      * no finalist code (APP) sits in the fourth or fifth place (such a code would have to become a winner's: withdraw it and run `issue --reissue`);
      * the copy is complete and the database passes its own checks; otherwise it is rolled back and the file is as it was.
    A copy of the old file is kept next to it (<file>.schema2.bak) before anything is changed."""
    path = Path(path)
    if not path.is_file():
        raise StoreError(f"no credentials database at {path}")
    try:
        conn = sqlite3.connect(str(path))
    except sqlite3.Error as exc:
        raise StoreError(f"cannot open {path}: {exc}") from None
    conn.isolation_level = None
    backup = path.with_name(path.name + ".schema2.bak")
    made_backup = False
    try:
        try:
            version = conn.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
        except sqlite3.Error:
            version = None
        if version and version[0] == SCHEMA_VERSION:
            return f"{path} is already schema {SCHEMA_VERSION} (winners are ranks 1-{codes.WINNER_PLACES}): nothing to do"
        if not version or version[0] != "2":
            raise StoreError(f"{path} is not a credentials database of schema 2 (nothing in it was changed)")
        expected = _squash(_TABLE)
        for new, old in _V2_RANKS:
            expected = expected.replace(new, old)
        stored = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'credentials'").fetchone()
        if not stored or _squash(stored[0]) != expected:
            raise StoreError(f"{path}: the credentials table does not look like a schema 2 table (was it edited by hand?). Nothing was changed")
        others = [f"{k} {n}" for k, n in conn.execute("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'") if n not in _KNOWN_OBJECTS]
        if others:
            raise StoreError(f"{path} holds more than the credentials database ({', '.join(others)}): a rebuild could lose it. Nothing was changed")
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or conn.execute("PRAGMA foreign_key_check").fetchall():
            raise StoreError(f"{path} fails its own integrity check: look at it before upgrading. Nothing was changed")
        stuck = conn.execute("SELECT count(*) FROM credentials WHERE category = 'APP' AND studio_rank BETWEEN 4 AND ?", (codes.WINNER_PLACES,)).fetchone()[0]
        if stuck:
            raise StoreError(f"{stuck} finalist code(s) (APP) sit in the fourth or fifth place, which are winners' places now: withdraw each (verify withdraw) and run "
                             "`verify issue --finals ... --reissue CODE` so the holder gets a winner's code. Nothing was changed")
        if backup.exists():
            raise StoreError(f"{backup} already exists: move it away first, so a copy of the old database is never overwritten. Nothing was changed")
        cols = ", ".join(COLUMNS)
        before = conn.execute(f"SELECT {cols} FROM credentials ORDER BY id").fetchall()
        shutil.copy2(path, backup)
        made_backup = True
        conn.execute("PRAGMA foreign_keys = OFF")  # a replaced code points at a NEWER one: the copy must not be checked row by row
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(_TABLE.replace("CREATE TABLE IF NOT EXISTS credentials (", "CREATE TABLE credentials_v3 (", 1))
            conn.execute(f"INSERT INTO credentials_v3 ({cols}) SELECT {cols} FROM credentials ORDER BY id")
            conn.execute("DROP TABLE credentials")
            conn.execute("ALTER TABLE credentials_v3 RENAME TO credentials")
            for statement in _INDEX_SQL:
                conn.execute(statement)
            conn.execute("UPDATE meta SET value = ? WHERE key = 'schema'", (SCHEMA_VERSION,))
            if conn.execute(f"SELECT {cols} FROM credentials ORDER BY id").fetchall() != before:
                raise StoreError("the copy differs from the original")
            if conn.execute("PRAGMA foreign_key_check").fetchall() or conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise StoreError("the new table fails its own checks")
            conn.execute("COMMIT")
        except (sqlite3.Error, StoreError) as exc:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise StoreError(f"the upgrade stopped ({exc}); the database is as it was. Nothing was changed") from None
        conn.execute("PRAGMA foreign_keys = ON")
        return (f"{path}: upgraded to schema {SCHEMA_VERSION}: winners are now ranks 1-{codes.WINNER_PLACES}; {len(before)} records kept unchanged; "
                f"a copy of the old database is {backup.name}")
    except StoreError:
        if made_backup:
            backup.unlink(missing_ok=True)  # nothing was changed, so no copy is needed (and a retry must not be blocked by it)
        raise
    finally:
        conn.close()


def all_rows(conn: sqlite3.Connection) -> list[Credential]:
    cur = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM credentials ORDER BY id")
    return [Credential(**dict(zip(COLUMNS, row))) for row in cur.fetchall()]


def get(conn: sqlite3.Connection, code: str) -> Credential | None:
    row = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM credentials WHERE verify_code = ?", (code,)).fetchone()
    return Credential(**dict(zip(COLUMNS, row))) if row else None


def insert(conn: sqlite3.Connection, cred: Credential) -> Credential:
    values = {c: getattr(cred, c) for c in COLUMNS if c != "id"}
    try:
        cur = conn.execute(f"INSERT INTO credentials ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})", tuple(values.values()))
    except sqlite3.IntegrityError as exc:
        raise StoreError(f"refused by the database ({exc}): {cred.category} {cred.source_ref}") from exc
    cred.id = cur.lastrowid
    return cred


def withdraw(conn: sqlite3.Connection, code: str, reason: str) -> Credential:
    reason = (reason or "").strip()
    if not reason:
        raise StoreError("a withdrawal needs a reason (it is kept privately, never shown)")
    cred = get(conn, code)
    if cred is None:
        raise StoreError(f"no such code: {code}")
    if cred.status != "valid":
        raise StoreError(f"{code} is already {cred.status}")
    conn.execute("UPDATE credentials SET status = 'withdrawn', withdrawn_reason = ? WHERE verify_code = ?", (reason, code))
    return get(conn, code)


def replace(conn: sqlite3.Connection, old: str, new: str) -> None:
    conn.execute("UPDATE credentials SET status = 'replaced', replaced_by = ? WHERE verify_code = ? AND status = 'valid'", (new, old))
