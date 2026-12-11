"""Correct a PUBLISHED certificate from the platform VM itself, over SSH, with no laptop of the owner's in between.

    cert-admin find "text"                                     who is this? (username, studio or code; never an organiser's or a held-back code as changeable)
    cert-admin rename CODE "New Name" --pdf the-new.pdf        a PARTICIPANT's name on the record, the verify page and the PDF (the code and its QR stay valid)
    cert-admin edit CODE --name "N" --studio "S" --pdf CODE.pdf  a WINNER's (or finalist's) name and/or studio: nothing else of the record can change
    cert-admin edit-many --rows fixed.json --pdf-dir DIR       the real names of the whole list in one step (what differs from the record is corrected)
    cert-admin add --rows rows.json --pdf-dir DIR              publish the winners' (and finalists') certificates in one safe step, with their records
    cert-admin publish-organisers --rows org.json --pdf-dir DIR  publish the organisers' certificates (the designer's PDFs) with the names printed on them; later: correct a name
    cert-admin upgrade-db                                      once: bring the credentials database to schema 3 (five winning places); keeps a backup
    cert-admin put-pdf CODE --pdf the-new.pdf                  only the PDF (the name stays)
    cert-admin withdraw CODE "reason"                          the page says the certificate is withdrawn, the PDF goes
    cert-admin status                                          what is on the platform and what was done last
    cert-admin selftest                                        after the set-up: does this server reproduce the live site? (changes nothing)

The finals certificates (winners, ACH; finalists, APP) are made with `python -m l3mon verify pdfs` on a laptop: it reads every QR code back and compares
it with the certificate's own address before printing, and every PDF it prints is titled with its own code. `add`, `edit` and `put-pdf` take only a PDF
whose title names the very code they are changing, so a certificate made for somebody else cannot be put on a code by mistake.

The certificate (PDF) is made by the person on his OWN computer and uploaded; nothing is printed here, so the server needs no browser. The command
works out the whole change on COPIES of the private credentials database (which lives on this VM; the platform database has no names), builds the
page with the same code that built the whole site, takes the given PDF instead of printing one, and CHECKS that the new build differs from the old
one in nothing but this code's page and this code's PDF. Only then, in this order, are the new files written beside the live ones, the real database is
changed (after a backup), and the files are swapped in. It stops, and changes nothing, when:

  * the code is an organiser's, a held-back one, withdrawn, or not a code of this site; the name or the PDF is not acceptable (a plain one-page PDF
    without scripts, launch actions, attachments or encryption, 5 MB at most);
  * another correction is running (a lock file; one left by a process that no longer exists is ignored); the server's copy of the design or of the tools
    is not the one the live site was made with (the new build would then change other certificates: it is refused before a single file is written);
  * anything fails before the swap: the real database has not been touched, or is put back from the backup made first.

If it is stopped DURING the swap (the disk, the power), the message says so and the SAME command run again finishes the job: every step can be repeated.
Every change is logged (who, what, old and new, the PDF's fingerprint). Settings: /etc/l3mon/verify/cert-admin.conf (KEY=VALUE lines; the keys are in
DEFAULTS below).
"""
from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import getpass
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import achievers, certificate, codes, site, store

CONF_PATH = "/etc/l3mon/verify/cert-admin.conf"
DEFAULTS = {
    "MASTER": "/etc/l3mon/verify/private/credentials.sqlite",   # the private database: the only record of the codes
    "LIVE": "/etc/l3mon/verify/site",                           # the folder nginx serves
    "TEMPLATE": "/etc/l3mon/verify/private/par-template.svg",  # the design the live site was made with (participants)
    "TEMPLATE_ACH": "/etc/l3mon/verify/private/ach-template.svg",  # the winners' design, byte for byte the one the PDFs were printed from (needed once winners are live)
    "TEMPLATE_APP": "/etc/l3mon/verify/private/app-template.svg",  # the finalists' design (only when finalists' certificates are live)
    "TEMPLATE_ORG": "/etc/l3mon/verify/private/org-template.svg",  # the organisers' design: only the identity the designer's PDFs are matched with (nothing is printed here)
    "SPONSORS": "/etc/l3mon/verify/private/sponsors",           # the sponsor folder the live site was made with
    "WORK": "/var/tmp/l3mon-cert-admin",                        # scratch space, on the same disk as LIVE (hard links are used when they are allowed)
    "LOG": "/etc/l3mon/verify/private/cert-admin.log",
    "BACKUPS": "/etc/l3mon/verify/private/backups",
    "HELD_BACK": "",                                            # codes that are valid in the database but not published (space separated)
    "BASE_URL": site.BASE_URL,
}
MAX_PDF = 5 * 1024 * 1024
# what a certificate that is served to the public must not carry (best effort on the raw bytes; a PDF that hides these in a compressed stream is
# the superior's own file, and every upload is logged with its fingerprint)
_BAD_PDF = (rb"/JavaScript", rb"/JS(?![A-Za-z])", rb"/Launch", rb"/EmbeddedFile", rb"/SubmitForm", rb"/ImportData", rb"/GoToR", rb"/Encrypt", rb"/RichMedia", rb"/XFA")
_PAGE = re.compile(rb"/Type\s*/Page(?![A-Za-z])")
_STREAM_BODY = re.compile(rb"(?<![A-Za-z])stream[\r\n]+.*?endstream", re.S)


def _syntax(data: bytes) -> bytes:
    """The PDF without the data inside its streams. A stream is compressed binary (a font, an image, the page's drawing): three of its random bytes can spell `/JS`,
    which has happened with a certificate from Canva (an embedded font). What the safety scan looks for is written in the PDF's own syntax: the dictionaries,
    including a stream's own dictionary, which come before its `stream` keyword."""
    return _STREAM_BODY.sub(b"stream endstream", data)
_ASSET = re.compile(r"""(?:href|src)="(/assets/[^"]+)"|url\((/assets/[^)]+)\)""")


class AdminError(Exception):
    pass


@dataclass
class Result:
    applied: bool
    plan: str
    code: str = ""
    changed: list[str] = field(default_factory=list)
    codes: list[str] = field(default_factory=list)       # every certificate the command is about (an add holds many)


def prefer_to_be_stopped_first(path="/proc/self/oom_score_adj") -> None:
    """If this machine ever runs out of memory, the kernel stops THIS process before the platform's: never the other way round (a process may always
    make itself a likelier victim). Nothing happens where there is no such file."""
    with contextlib.suppress(OSError):
        Path(path).write_text("1000", encoding="ascii")


# ------------------------------------------------------------------ settings, checks

def load_config(path=None) -> dict:
    path = Path(path or os.environ.get("L3MON_CERT_ADMIN_CONF") or CONF_PATH)
    cfg = dict(DEFAULTS)
    if path.is_file():
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            key, sep, val = s.partition("=")
            key, val = key.strip(), val.strip()
            if not sep or key not in DEFAULTS:
                raise AdminError(f"{path} line {n}: unknown setting {key!r} (known: {', '.join(DEFAULTS)})")
            if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                val = val[1:-1]
            cfg[key] = val
    return cfg


def clean_name(name: str, what: str = "a name") -> str:
    name = name or ""
    if any(ord(c) < 32 for c in name) or "{" in name or "}" in name:
        raise AdminError(f"{what} cannot hold a tab, a line break, a control character or braces")
    name = name.strip()
    if not name or len(name) > 60:
        raise AdminError(f"{what} must be 1 to 60 characters")
    return name


def read_pdf(path) -> bytes:
    p = Path(path)
    if not p.is_file():
        raise AdminError(f"no such file: {p}")
    size = p.stat().st_size
    if size == 0 or size > MAX_PDF:
        raise AdminError(f"{p.name}: the PDF must be between 1 byte and {MAX_PDF // 1024 // 1024} MB (this one is {size} bytes)")
    data = p.read_bytes()
    if not data.startswith(b"%PDF-"):
        raise AdminError(f"{p.name} does not start like a PDF")
    if b"%%EOF" not in data[-2048:]:
        raise AdminError(f"{p.name} has no end of file mark: the upload may be incomplete")
    syntax = _syntax(data)
    if len(_PAGE.findall(syntax)) > 1:
        raise AdminError(f"{p.name} has more than one page: a certificate is one page")
    for pattern in _BAD_PDF:
        if re.search(pattern, syntax):
            raise AdminError(f"{p.name} holds {pattern.decode().split('(')[0]}: a certificate must be a plain PDF (no scripts, actions, attachments or encryption); save it again as a plain PDF")
    return data


def read_certificate_pdf(path, code: str) -> bytes:
    """A PDF for a WINNER's or finalist's certificate: a plain one-page PDF (read_pdf) that names this very code in its title. `verify pdfs` titles every
    certificate it prints with its own code, so a certificate made for somebody else, or one made some other way, is refused here."""
    data = read_pdf(path)
    name = Path(path).name
    title = achievers.pdf_title(data)
    if title is None:
        raise AdminError(f"{name} does not say which certificate it is (it has no title). Make the certificate with `python -m l3mon verify pdfs` on your computer, "
                         "which names every PDF with its own code")
    named = set(re.findall(r"L3M0N26-[A-Z]{3}-[A-Z0-9]{5}", title))
    if named != {code}:
        raise AdminError(f"{name} is the certificate of {', '.join(sorted(named)) or repr(title)}, not of {code}: it would put somebody else's certificate on this code")
    return data


def _held(cfg) -> set[str]:
    return set(cfg["HELD_BACK"].split())


# Until the organisers' certificates are published, an organiser is a record and nothing else: every build of the site leaves them out. Publishing them sets this
# flag in the record's own `meta` table, in the same step that adds their pages and PDFs, so a build from a record with the flag includes them and one without does not.
ORG_FLAG = "organisers_published"


def _flag_set(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("select value from meta where key = ?", (ORG_FLAG,)).fetchone()
    except sqlite3.Error:
        return False
    return row is not None and row[0] == "1"


def _organisers_published(cfg) -> bool:
    conn = _ro(cfg)
    try:
        return _flag_set(conn)
    finally:
        conn.close()


def _ro(cfg) -> sqlite3.Connection:
    master = Path(cfg["MASTER"])
    if not master.is_file():
        raise AdminError(f"no credentials database at {master}")
    return sqlite3.connect(f"file:{master.as_posix()}?mode=ro", uri=True)


PARTICIPANTS = ("PAR",)
FINALS = ("ACH", "APP")


def _changeable(cfg, code: str, *, allow_withdrawn: bool = False, categories: tuple = PARTICIPANTS) -> tuple:
    """The row (category, status, username, studio, place, issue date, name) of a valid, published code of one of these categories, or an AdminError saying why not."""
    if not codes.CODE_RE.match(code or ""):
        raise AdminError(f"{code!r} is not a certificate code (it reads like L3M0N26-PAR-BKXQT)")
    conn = _ro(cfg)
    try:
        row = conn.execute("select category, status, username, studio_name, studio_rank, issue_date, name from credentials where verify_code = ?", (code,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise AdminError(f"{code}: no such code in the database")
    if row[0] not in categories:
        if row[0] == "PAR":
            raise AdminError(f"{code} is a participant (PAR) code: change it with `cert-admin rename`")
        if row[0] in FINALS:
            raise AdminError(f"{code} is a {row[0]} code: winners' and finalists' certificates are changed with `cert-admin edit`")
        if _organisers_published(cfg):
            raise AdminError(f"{code} is an organiser's code: the name of a published organiser's certificate is changed with `cert-admin publish-organisers` "
                             "(the corrected list and the new PDF), and only its PDF with `cert-admin put-pdf`")
        raise AdminError(f"{code} is a {row[0]} code: an organiser's certificate is not handled here")
    if code in _held(cfg):
        raise AdminError(f"{code} is held back and not published: there is nothing live to correct")
    if row[1] != "valid" and not (allow_withdrawn and row[1] == "withdrawn"):
        raise AdminError(f"{code} is {row[1]}: only a valid certificate can be changed")
    return row


def who_am_i() -> str:
    return os.environ.get("SUDO_USER") or getpass.getuser()


# ------------------------------------------------------------------ looking things up

def find(cfg, text: str) -> list[dict]:
    text = (text or "").strip()
    if not text or len(text) > 60:
        raise AdminError("give 1 to 60 characters of a username, a studio name or a code")
    needle = text.casefold()
    conn = _ro(cfg)
    try:
        rows = conn.execute("select verify_code, category, status, name, username, studio_name, studio_rank, issue_date from credentials order by id").fetchall()
        organisers_live = _flag_set(conn)
    finally:
        conn.close()
    held = _held(cfg)
    out = []
    for code, cat, status, name, user, studio, rank, issued in rows:
        who = name if cat == "ORG" else user
        if not any(needle in (v or "").casefold() for v in (code, who, studio)):
            continue
        org_note = "organiser: changed with publish-organisers" if organisers_live else "organiser: not handled here"
        note = "held back: not published" if code in held else org_note if cat == "ORG" else ""
        out.append({"code": code, "category": cat, "status": status, "name": who, "studio": studio or "", "note": note, "rank": rank, "issue_date": issued})
    return out


# ------------------------------------------------------------------ the work

def _lock_is_stale(text: str) -> bool:
    """A lock written by a process on THIS machine that is no longer running. (Only where that can be told safely.)"""
    if os.name != "posix":
        return False
    m = re.search(r"pid (\d+), host (\S+),", text)
    if not m or m.group(2) != socket.gethostname():
        return False
    try:
        os.kill(int(m.group(1)), 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return False


@contextlib.contextmanager
def _locked(cfg, who: str):
    root = Path(cfg["WORK"])
    root.mkdir(parents=True, exist_ok=True)
    lock = root / ".cert-admin.lock"
    for attempt in (1, 2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o660)
            break
        except FileExistsError:
            try:
                who_else = lock.read_text(encoding="utf-8").strip()
            except OSError:
                who_else = "unknown"
            if attempt == 1 and _lock_is_stale(who_else):
                with contextlib.suppress(OSError):
                    lock.unlink()
                continue
            raise AdminError(f"another correction is running ({who_else}; lock file {lock}). Wait for it. If you are sure nobody is working, delete that file.") from None
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(f"{who}, pid {os.getpid()}, host {socket.gethostname()}, {dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}")
    try:
        yield root
    finally:
        with contextlib.suppress(OSError):
            lock.unlink()


def _link_tree(src: Path, dst: Path) -> None:
    """A copy of the folder made of hard links where those are allowed (no data is copied), else of copies. The build replaces files by writing new ones,
    so the originals stay as they are."""
    for root, _, files in os.walk(src):
        rel = Path(root).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for f in files:
            s, d = Path(root) / f, dst / rel / f
            try:
                os.link(s, d)
            except OSError:
                shutil.copy2(s, d)


def _copy_db(source: Path, dest: Path) -> None:
    """A consistent copy of a database (SQLite's own backup, so a write in progress cannot give half a file)."""
    src = sqlite3.connect(f"file:{Path(source).as_posix()}?mode=ro", uri=True)
    try:
        out = sqlite3.connect(dest)
        try:
            src.backup(out)
        finally:
            out.close()
    finally:
        src.close()


def _backup(cfg, code: str) -> Path:
    dest = Path(cfg["BACKUPS"])
    dest.mkdir(parents=True, exist_ok=True)
    target = dest / f"credentials-{dt.datetime.now(dt.timezone.utc):%Y%m%dT%H%M%SZ}-{code}.sqlite"
    _copy_db(Path(cfg["MASTER"]), target)
    with contextlib.suppress(OSError):
        os.chmod(target, 0o660)
    return target


def _mutate(db: Path, mutate) -> None:
    conn = sqlite3.connect(db)
    try:
        with conn:
            mutate(conn)
        if conn.execute("pragma integrity_check").fetchone()[0] != "ok":
            raise AdminError("the database failed its integrity check after the change")
    except (sqlite3.Error, store.StoreError) as exc:
        raise AdminError(f"the database refused the change: {exc}") from None
    finally:
        conn.close()


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _log(cfg, who: str, action: str, code: str, old: str, new: str, pdf_sha: str, backup) -> None:
    clean = lambda s: re.sub(r"[\t\r\n]+", " ", str(s))  # noqa: E731
    line = "\t".join(clean(x) for x in (dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), who, action, code, old, "->", new, pdf_sha, backup or "-"))
    log = Path(cfg["LOG"])
    log.parent.mkdir(parents=True, exist_ok=True)
    with open(log, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    with contextlib.suppress(OSError):
        os.chmod(log, 0o660)


def _confirm(plan: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    print(plan)
    try:
        answer = input("Type yes to do it: ").strip().lower()
    except EOFError:
        raise AdminError("there is nobody to ask: run it again with --yes to do it, or with --dry-run to only look") from None
    return answer in ("yes", "y")


def _discard(staged) -> None:
    for tmp, *_ in staged:
        with contextlib.suppress(OSError):
            Path(tmp).unlink()


@dataclass
class _Plan:
    after: Path                     # the folder the new files come from
    install: list[str]              # files to put in place (build.json is not among them: its new text is below)
    remove: list[str]               # files to take away
    build_json: bytes               # the live build.json, brought up to date for exactly these files


def _apply(cfg, *, action: str, code: str, mutate, pdf: bytes | None, expect_changed: set[str], expect_removed: set[str], old: str, new: str,
           who: str, check_page, pdfs: dict | None = None, expect_added: set[str] = frozenset(), log_items: list | None = None) -> list[str]:
    """The whole change. The real database is touched only when the new files are built, checked and staged beside the live ones; the files are
    swapped in last. A failure before that leaves everything as it was; one during the swap says so, and the same command run again finishes it.

    pdf: the one PDF a single-certificate command brings (for `code`); pdfs: code -> PDF for a command that brings several. expect_added: files that are
    NEW on the live site (the pages and PDFs of an add). check_page: a text the live page of `code` must show afterwards, or {code: [texts]} for several.
    log_items: [(code, old, new, pdf fingerprint)], one log line each (default: one line for `code`)."""
    live = Path(cfg["LIVE"])
    if not (live / "build.json").is_file():
        raise AdminError(f"{live} is not a published site (no build.json)")
    master = Path(cfg["MASTER"])
    pdfs = dict(pdfs or {})
    if pdf is not None:
        pdfs[code] = pdf
    checks = {code: [check_page]} if isinstance(check_page, str) else dict(check_page or {})
    with _locked(cfg, who) as root:
        run = Path(tempfile.mkdtemp(prefix="run-", dir=root))
        staged: list = []
        backup = None
        phase = "check"
        try:
            _require_current_schema(cfg)
            _require_designs(cfg, live)
            before_db, after_db = run / "record-before.sqlite", run / "record-after.sqlite"
            _copy_db(master, before_db)
            shutil.copyfile(before_db, after_db)
            if mutate is not None:
                _mutate(after_db, mutate)                         # on a COPY: the real record is not touched yet
            plan = _build_and_check(cfg, run, live, code, pdfs, before_db, after_db, expect_changed, expect_removed, set(expect_added))
            staged = _stage(live, plan)
            phase = "record"
            if mutate is not None:
                backup = _backup(cfg, code)
                _mutate(master, mutate)
            phase = "swap"
            written = _swap(live, plan, staged)
            staged = []
            for c, texts in checks.items():
                page = (live / "c" / f"{c}.html").read_text(encoding="utf-8")
                for text in texts:
                    if site.e(text) not in page:
                        raise AdminError(f"the live page of {c} does not show {text!r} after the change: look at it now, and run the command again")
            for item in log_items or [(code, old, new, _sha(pdf) if pdf else "-")]:
                _log(cfg, who, action, item[0], item[1], item[2], item[3], backup.name if backup else None)
            return written
        except BaseException as exc:
            if phase in ("check", "record"):
                _discard(staged)
                if phase == "record" and backup is not None:
                    shutil.copyfile(backup, master)               # the record is back as it was; nothing was published
            if isinstance(exc, AdminError):
                raise
            if not isinstance(exc, Exception):
                raise                                              # an interruption by the person: nothing more to say
            if phase == "swap":
                raise AdminError(f"{type(exc).__name__}: {exc}. THE LIVE SITE MAY BE HALF UPDATED: run the same command again to finish it.") from None
            raise AdminError(f"{type(exc).__name__}: {exc}. Nothing was published and the record is as it was.") from None
        finally:
            shutil.rmtree(run, ignore_errors=True)


def _publishable(cfg, source: Path, dest: Path) -> None:
    shutil.copyfile(source, dest)
    c = sqlite3.connect(dest)
    try:
        if not _flag_set(c):
            c.execute("delete from credentials where category = 'ORG'")      # the organisers are published only once their flag is set (publish-organisers)
        for held in _held(cfg):
            c.execute("delete from credentials where verify_code = ?", (held,))
        c.commit()
    finally:
        c.close()


DESIGN_SETTING = {"PAR": "TEMPLATE", "ACH": "TEMPLATE_ACH", "APP": "TEMPLATE_APP", "ORG": "TEMPLATE_ORG"}


def _designs(cfg) -> dict:
    """The designs this server has: the participants' (always needed) and the winners' and finalists' (when their file is there)."""
    designs = {}
    for cat, key in DESIGN_SETTING.items():
        path = cfg.get(key)
        if cat == "PAR" or (path and Path(path).is_file()):
            try:
                designs[cat] = certificate.load(Path(path))
            except (certificate.CertificateError, OSError) as exc:
                raise AdminError(f"the {cat} design on this server ({path}) cannot be used: {exc}") from None
    return designs


def _build_kwargs(cfg) -> dict:
    sponsors = Path(cfg["SPONSORS"])
    return dict(sponsors_dir=sponsors if sponsors.is_dir() else None, base_url=cfg["BASE_URL"], certificates=_designs(cfg))


def _require_designs(cfg, live: Path) -> None:
    """The live site holds PDFs of some categories: this server must have the design of every one of them, or its build would drop those PDFs."""
    have = _designs(cfg)
    held = json.loads((live / "build.json").read_text(encoding="utf-8")).get("certificates", {})
    lacking = sorted({c.split("-")[1] for c in held} - set(have))
    if lacking:
        keys = ", ".join(f"{DESIGN_SETTING[c]} ({cfg.get(DESIGN_SETTING[c], '?')})" for c in lacking if c in DESIGN_SETTING)
        raise AdminError(f"the live site holds {', '.join(lacking)} certificates but this server has no design for them: put the design the PDFs were printed from "
                         f"at {keys}. Nothing was changed.")


def _refuse_to_print(code: str, html: str, iso: str) -> bytes:
    raise AdminError(f"the build wants to print {code}: the design on the server is not the one the live site was made with (every other certificate would be "
                     "printed again). Nothing was changed.")


def _missing_assets(live: Path, html: str) -> list[str]:
    """What a page points to under /assets/ (styles, scripts, logos) that the live site does not have."""
    return sorted({m for a, b in _ASSET.findall(html) for m in [a or b] if not (live / m.lstrip("/")).is_file()})


def selftest(cfg, who: str | None = None) -> str:
    """Run once after the set-up and after any change of the tools: build the whole site again from the record on this server, with this server's design,
    sponsors and tools, and check that no certificate would have to be printed and that every page finds its styles and logos. Changes nothing."""
    live = Path(cfg["LIVE"])
    if not (live / "build.json").is_file():
        raise AdminError(f"{live} is not a published site (no build.json)")
    with _locked(cfg, who or who_am_i()) as root:
        run = Path(tempfile.mkdtemp(prefix="selftest-", dir=root))
        try:
            _require_current_schema(cfg)
            _require_designs(cfg, live)
            pub = run / "now.sqlite"
            _publishable(cfg, Path(cfg["MASTER"]), pub)
            out = run / "site"
            _link_tree(live, out)
            site.build(pub, out, printer=_refuse_to_print, **_build_kwargs(cfg))      # every PDF is reused from the live site; none is printed
            missing = set()
            for page in [out / "index.html", *sorted((out / "c").glob("*.html"))]:
                missing |= set(_missing_assets(live, page.read_text(encoding="utf-8")))
            if missing:
                raise AdminError(f"the pages would point to files the live site does not have ({', '.join(sorted(missing)[:3])}): the sponsors or the tools on the server "
                                 "differ from what built the live site")
            now = json.loads((out / "build.json").read_text(encoding="utf-8"))
            was = json.loads((live / "build.json").read_text(encoding="utf-8"))
            pages = sum(1 for k in now["files"] if k.startswith("c/") and k.endswith(".html"))
            drawn = sum(1 for k, v in was.get("files", {}).items() if k.endswith(".html") and now["files"].get(k) != v)
            pdfs = sum(1 for k, v in was.get("files", {}).items() if k.endswith(".pdf") and now["files"].get(k) != v)
            if pdfs:
                raise AdminError(f"{pdfs} live PDFs differ from the ones this server would reuse: the live folder was changed by hand. Look at it before correcting anything")
            return (f"OK: the design and the sponsors on this server reproduce the live site ({pages} certificate pages, {len(now['certificates'])} PDFs, none would be printed again)."
                    + (f" {drawn} pages are drawn a little differently by this server's tools than they were when the site was built: harmless, a correction only ever writes "
                       "the corrected certificate's own files." if drawn else ""))
        finally:
            shutil.rmtree(run, ignore_errors=True)


def _build_and_check(cfg, run: Path, live: Path, code: str, pdfs: dict, before_db: Path, after_db: Path, expect_changed: set[str], expect_removed: set[str],
                     expect_added: set[str] = frozenset()) -> _Plan:
    """Two builds with the SAME tools on this server: one from the record as it was, one as it will be. Their difference is the change, whatever tools built
    the live site (older ones draw the pages a little differently); it must be the pages and PDFs the command is for and nothing else.
    pdfs: code -> the PDF a person brought for it (the builds print nothing: a certificate that would need printing stops the run)."""
    kw = _build_kwargs(cfg)

    def before_printer(c_: str, html: str, iso: str) -> bytes:
        # normally every PDF is reused. The exception is a code the command is about, when an earlier run stopped half way: the record already holds the new
        # values while the live PDF is still the old one (or not there yet), so its key differs. The live file is then the PDF "as it was".
        if c_ in pdfs:
            live_pdf = live / "c" / f"{c_}.pdf"
            if live_pdf.is_file():
                return live_pdf.read_bytes()
            if f"c/{c_}.pdf" in expect_added:
                return pdfs[c_]
        return _refuse_to_print(c_, html, iso)

    def after_printer(c_: str, html: str, iso: str) -> bytes:
        if c_ not in pdfs:
            return _refuse_to_print(c_, html, iso)
        return pdfs[c_]

    pub_before, pub_after = run / "before.sqlite", run / "after.sqlite"
    _publishable(cfg, before_db, pub_before)
    _publishable(cfg, after_db, pub_after)
    before, after = run / "before", run / "after"
    _link_tree(live, before)
    site.build(pub_before, before, printer=before_printer, **kw)
    _link_tree(live, after)
    for c_ in pdfs:
        with contextlib.suppress(FileNotFoundError):
            (after / "c" / f"{c_}.pdf").unlink()                    # not reused: this PDF comes from the person
    site.build(pub_after, after, printer=after_printer, **kw)
    bf = json.loads((before / "build.json").read_text(encoding="utf-8"))
    af = json.loads((after / "build.json").read_text(encoding="utf-8"))
    bfiles, afiles = bf.get("files", {}), af.get("files", {})
    added = set(afiles) - set(bfiles)
    removed = set(bfiles) - set(afiles)
    changed = {f for f in set(bfiles) & set(afiles) if bfiles[f] != afiles[f]}
    unexpected = (added - expect_added) | (removed - expect_removed) | (changed - expect_changed)
    if unexpected:
        raise AdminError(f"the change would touch files it should not ({', '.join(sorted(unexpected)[:5])}{' ...' if len(unexpected) > 5 else ''}). Nothing was changed.")
    absent = sorted(expect_added - set(afiles))
    if absent:
        raise AdminError(f"the build does not produce {len(absent)} of the files this command adds ({', '.join(absent[:3])}{' ...' if len(absent) > 3 else ''}): does this server "
                         "have the design for that kind of certificate (TEMPLATE_ACH, TEMPLATE_APP)? Nothing was changed.")
    # the new and corrected pages must find everything they point to on the live site (styles, scripts, logos): a change never adds files of that kind
    for rel in sorted(f for f in (expect_changed | expect_added) if f.endswith(".html") and (after / f).is_file()):
        missing = _missing_assets(live, (after / rel).read_text(encoding="utf-8"))
        if missing:
            raise AdminError(f"the page {rel} would point to files the live site does not have ({', '.join(missing[:3])}): the tools or the sponsors on the server differ "
                             "from what built the live site. Nothing was changed.")
    # what is put in place is what the command is for, every time (so a run that stopped half way is finished by running it again), not only what differs
    install = sorted(f for f in (expect_changed | expect_added) if f in afiles)
    remove = sorted(f for f in expect_removed if (live / f).exists())
    # the live build.json, kept truthful about the live files: only this change is written into it
    live_json = json.loads((live / "build.json").read_text(encoding="utf-8"))
    files = dict(live_json.get("files", {}))
    for rel in install:
        files[rel] = afiles[rel]
    for rel in expect_removed:
        files.pop(rel, None)
    live_json["files"] = dict(sorted(files.items()))
    certs = dict(live_json.get("certificates", {}))
    for c_ in {code, *pdfs}:
        if c_ in af.get("certificates", {}):
            certs[c_] = af["certificates"][c_]
        else:
            certs.pop(c_, None)
    if certs:
        live_json["certificates"] = dict(sorted(certs.items()))
    live_json["counts"], live_json["pages"] = af["counts"], af["pages"]
    return _Plan(after, install, remove, (json.dumps(live_json, indent=1, sort_keys=True) + "\n").encode("utf-8"))


def _stage(live: Path, plan: _Plan) -> list:
    """Write every new file beside its live file (a failure here changes nothing that is live); build.json is the last of them."""
    staged: list = []
    try:
        for rel in plan.install:
            dest = live / rel
            tmp = dest.with_name(f".{dest.name}.new-{os.getpid()}")
            shutil.copyfile(plan.after / rel, tmp)
            os.chmod(tmp, 0o644)
            staged.append((tmp, dest, rel, site._file_digest(plan.after / rel)))
        bj = live / "build.json"
        bj_tmp = bj.with_name(f".build.json.new-{os.getpid()}")
        bj_tmp.write_bytes(plan.build_json)
        os.chmod(bj_tmp, 0o644)
        staged.append((bj_tmp, bj, "build.json", _sha(plan.build_json)))
    except BaseException:
        _discard(staged)
        raise
    return staged


def _swap(live: Path, plan: _Plan, staged: list) -> list[str]:
    """Put the staged files in place, one rename each, build.json last; then take away what has to go. Anything not yet swapped is cleaned up if it fails."""
    done = 0
    try:
        for tmp, dest, rel, digest in staged:
            os.replace(tmp, dest)
            done += 1
        for rel in plan.remove:
            with contextlib.suppress(FileNotFoundError):
                (live / rel).unlink()
    except BaseException:
        _discard(staged[done:])
        raise
    for _, dest, rel, digest in staged:
        if site._file_digest(dest) != digest:
            raise AdminError(f"THE LIVE FILE {rel} DOES NOT MATCH WHAT WAS BUILT: run the same command again")
    return [rel for _, _, rel, _ in staged] + plan.remove


# ------------------------------------------------------------------ the commands

def _set_username(code: str, name: str):
    def run(conn: sqlite3.Connection) -> None:
        n = conn.execute("update credentials set username = ? where verify_code = ? and category = 'PAR' and status = 'valid'", (name, code)).rowcount
        if n != 1:
            raise AdminError(f"{code}: {n} records changed instead of one: refused")
    return run


def rename(cfg, code: str, new_name: str, pdf_path=None, *, dry_run: bool = False, assume_yes: bool = False, who: str | None = None,
           keep_pdf: bool = False) -> Result:
    new_name = clean_name(new_name)
    if (pdf_path is None) == (not keep_pdf):
        if pdf_path is None:
            raise AdminError("give the new certificate with --pdf FILE (or --keep-pdf to leave the PDF as it is)")
        raise AdminError("use either --pdf FILE or --keep-pdf, not both")
    row = _changeable(cfg, code)
    live_pdf = Path(cfg["LIVE"]) / "c" / f"{code}.pdf"
    if keep_pdf:
        if not live_pdf.is_file():
            raise AdminError(f"{code} has no live PDF to keep")
        pdf = live_pdf.read_bytes()
        pdf_note = "the live PDF stays as it is"
    else:
        pdf = read_pdf(pdf_path)
        pdf_note = f"the PDF {Path(pdf_path).name} ({len(pdf)} bytes, fingerprint {_sha(pdf)[:12]}) replaces the live one"
    plan = (f"{code} (studio {row[3]!r}): the name {row[2]!r} becomes {new_name!r}; {pdf_note}; "
            f"the verify page is rebuilt; no other file changes (the code and its QR stay valid).")
    if dry_run:
        return Result(False, plan, code)
    if not _confirm(plan, assume_yes):
        return Result(False, plan, code)
    changed = _apply(cfg, action="rename", code=code, mutate=_set_username(code, new_name),
                     pdf=pdf, expect_changed={f"c/{code}.html", f"c/{code}.pdf"}, expect_removed=set(), old=row[2], new=new_name, who=who or who_am_i(), check_page=new_name)
    return Result(True, plan, code, changed)


def put_pdf(cfg, code: str, pdf_path, *, dry_run: bool = False, assume_yes: bool = False, who: str | None = None) -> Result:
    row = _changeable(cfg, code, categories=PARTICIPANTS + FINALS + (("ORG",) if _organisers_published(cfg) else ()))
    organiser = row[0] == "ORG"
    pdf = read_certificate_pdf(pdf_path, code) if row[0] in FINALS or organiser else read_pdf(pdf_path)
    holder = row[6] if organiser else row[2]
    plan = (f"{code} (name {holder!r}" + ("" if organiser else f", studio {row[3]!r}") + f"): the PDF {Path(pdf_path).name} ({len(pdf)} bytes, "
            f"fingerprint {_sha(pdf)[:12]}) replaces the live one; nothing else changes.")
    if dry_run:
        return Result(False, plan, code)
    if not _confirm(plan, assume_yes):
        return Result(False, plan, code)
    changed = _apply(cfg, action="put-pdf", code=code, mutate=None, pdf=pdf, expect_changed={f"c/{code}.pdf"}, expect_removed=set(),
                     old=holder, new=holder, who=who or who_am_i(), check_page=None)
    return Result(True, plan, code, changed)


def withdraw(cfg, code: str, reason: str, *, dry_run: bool = False, assume_yes: bool = False, who: str | None = None) -> Result:
    reason = (reason or "").strip()
    if not reason:
        raise AdminError("a withdrawal needs a reason (it is kept privately, never shown)")
    # an organiser's certificate can be withdrawn once the organisers are published (it is the way back from a certificate put on the wrong code)
    row = _changeable(cfg, code, allow_withdrawn=True, categories=PARTICIPANTS + FINALS + (("ORG",) if _organisers_published(cfg) else ()))
    again = row[1] == "withdrawn"        # an earlier run changed the record and stopped before the files: only the files are finished now
    holder = f"{row[6]!r}" if row[0] == "ORG" else f"{row[2]!r}, studio {row[3]!r}"
    plan = (f"{code} ({holder}) is WITHDRAWN: its page says so without any name, its PDF is removed. Reason (private): {reason}"
            + ("  [already withdrawn in the record: only the live files are made to match]" if again else ""))
    if dry_run:
        return Result(False, plan, code)
    if not _confirm(plan, assume_yes):
        return Result(False, plan, code)
    changed = _apply(cfg, action="withdraw", code=code, mutate=None if again else (lambda conn: store.withdraw(conn, code, reason)), pdf=None,
                     expect_changed={f"c/{code}.html"}, expect_removed={f"c/{code}.pdf"}, old=row[6] if row[0] == "ORG" else row[2], new=f"withdrawn: {reason}", who=who or who_am_i(),
                     check_page=None)
    return Result(True, plan, code, changed)


# ------------------------------------------------------------------ the finals certificates: edit (name, studio) and add

def _set_names(code: str, name: str | None, studio: str | None):
    """The ONLY change an edit makes to a record: the holder's name and/or the studio's name of this one valid winner or finalist. The code, the place, the date, the
    status and everything else are not in the statement, so they cannot change (and the QR code, which is drawn from the code, stays the same)."""
    def run(conn: sqlite3.Connection) -> None:
        sets, args = [], []
        if name is not None:
            sets.append("username = ?")
            args.append(name)
        if studio is not None:
            sets.append("studio_name = ?")
            args.append(studio)
        n = conn.execute(f"update credentials set {', '.join(sets)} where verify_code = ? and category in ('ACH', 'APP') and status = 'valid'", (*args, code)).rowcount
        if n != 1:
            raise AdminError(f"{code}: {n} records changed instead of one: refused")
    return run


def edit(cfg, code: str, name: str | None = None, studio: str | None = None, pdf_path=None, dry_run: bool = False, assume_yes: bool = False,
         who: str | None = None) -> Result:
    """Change the NAME and/or the STUDIO of a winner's (or finalist's) certificate. The code, the place and the date stay, and so does the QR code on the
    certificate: it is drawn from the code. The new certificate (the PDF made with `verify pdfs`) is required: the name and the studio are printed on it."""
    if name is None and studio is None:
        raise AdminError("say what to change: --name \"New Name\" and/or --studio \"New Studio\" (nothing else of a certificate can be changed)")
    name = clean_name(name, "a name") if name is not None else None
    studio = clean_name(studio, "a studio name") if studio is not None else None
    row = _changeable(cfg, code, categories=FINALS)
    if pdf_path is None:
        raise AdminError("give the new certificate with --pdf FILE: the name and the studio are printed on it, so it is made again with "
                         f"`python -m l3mon verify pdfs --code {code} --name ... --studio ...` on your own computer")
    pdf = read_certificate_pdf(pdf_path, code)
    new_name, new_studio = (name if name is not None else row[2]), (studio if studio is not None else row[3])
    plan = (f"{code} (place {codes.ordinal(row[4])}, issued {row[5]}): the name {row[2]!r} becomes {new_name!r}, the studio {row[3]!r} becomes {new_studio!r}; "
            f"the PDF {Path(pdf_path).name} ({len(pdf)} bytes, fingerprint {_sha(pdf)[:12]}) replaces the live one; the verify page is rebuilt; no other file changes "
            "(the code, the place, the date and the QR code do not change).")
    if dry_run:
        return Result(False, plan, code, codes=[code])
    if not _confirm(plan, assume_yes):
        return Result(False, plan, code, codes=[code])
    changed = _apply(cfg, action="edit", code=code, mutate=_set_names(code, name, studio), pdf=pdf, expect_changed={f"c/{code}.html", f"c/{code}.pdf"}, expect_removed=set(),
                     old=f"{row[2]} / {row[3]}", new=f"{new_name} / {new_studio}", who=who or who_am_i(), check_page={code: [new_name, new_studio]})
    return Result(True, plan, code, changed, [code])


def _schema_of(cfg) -> str | None:
    conn = _ro(cfg)
    try:
        row = conn.execute("select value from meta where key = 'schema'").fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return row[0] if row else None


def _require_current_schema(cfg) -> None:
    version = _schema_of(cfg)
    if version != store.SCHEMA_VERSION:
        raise AdminError(f"the credentials database on this server is schema {version}, and this needs schema {store.SCHEMA_VERSION} (five winning places). Bring it up to "
                         "date once with: cert-admin upgrade-db   (it keeps a backup). Nothing was changed.")


_SAME = "category, issue_date, source_ref, name, username, studio_name, studio_rank, status"


def _as_recorded(r: store.Credential) -> tuple:
    """A list entry as the record would hold it (the columns of _SAME), to compare an entry with a record."""
    return (r.category, r.issue_date, r.source_ref, r.name, r.username, r.studio_name, r.studio_rank, "valid")


def _insert_rows(rows):
    """Put each row in the record. A row that is already there with exactly the same data is left (so a run that stopped half way can be run again); one that is
    there with other data stops everything."""
    def run(conn: sqlite3.Connection) -> None:
        for r in rows:
            have = conn.execute(f"select {_SAME} from credentials where verify_code = ?", (r.verify_code,)).fetchone()
            if have is None:
                store.insert(conn, r)
            elif have != _as_recorded(r):
                raise AdminError(f"{r.verify_code} is already in the record with other data: an add never changes a record (use `cert-admin edit`)")
    return run


def add(cfg, rows_path, pdf_dir, *, dry_run: bool = False, assume_yes: bool = False, who: str | None = None) -> Result:
    """Put new certificates on the platform: the winners' (and finalists') records, pages and PDFs, in one checked step, and organisers' records (no page, until
    the organisers' certificates are published with `publish-organisers`; from then on a new organiser gets a page and a PDF like a winner). The list is the file
    `verify pdfs` was given; <pdf-dir>/<CODE>.pdf is the certificate of each winner and finalist (and of each organiser, once they are published)."""
    try:
        rows = achievers.read_rows(rows_path)
    except achievers.RowsError as exc:
        raise AdminError(str(exc)) from None
    if not rows:
        raise AdminError("the list holds no certificates")
    _require_current_schema(cfg)
    organisers_live = _organisers_published(cfg)
    finals = [r for r in rows if r.category in FINALS + (("ORG",) if organisers_live else ())]       # the ones that get a page and a PDF
    pdf_dir = Path(pdf_dir)
    if finals and not pdf_dir.is_dir():
        raise AdminError(f"no such folder: {pdf_dir} (it holds <CODE>.pdf for every winner)")
    held = _held(cfg)
    conn = _ro(cfg)
    try:
        have = {c: tuple(r) for c, *r in conn.execute(f"select verify_code, {_SAME} from credentials")}
        suffixes = {c.rsplit("-", 1)[-1]: c for c in have}
        people = {(cat, ref) for cat, ref in conn.execute("select category, source_ref from credentials where status = 'valid'")}
    finally:
        conn.close()
    already = 0
    for r in rows:
        if r.verify_code in held:
            raise AdminError(f"{r.verify_code} is on the held-back list of this server: it is not published, so it is not added")
        if r.verify_code in have:
            if have[r.verify_code] != _as_recorded(r):
                raise AdminError(f"{r.verify_code} is already in the record with other data: an add never changes a record (use `cert-admin edit`)")
            already += 1
        else:
            if r.suffix in suffixes:
                raise AdminError(f"{r.verify_code}: the five letters {r.suffix} are already used by {suffixes[r.suffix]}: every code's five letters are unique")
            if (r.category, r.source_ref) in people:
                raise AdminError(f"{r.verify_code}: {r.source_ref!r} already has a valid {r.category} certificate")
    designs = _designs(cfg)
    for cat in sorted({r.category for r in finals}):
        if cat not in designs:
            raise AdminError(f"this server has no design for {cat} certificates ({DESIGN_SETTING[cat]} = {cfg.get(DESIGN_SETTING[cat], '?')}): put the file the PDFs were printed from there")
    pdfs = {r.verify_code: read_certificate_pdf(pdf_dir / f"{r.verify_code}.pdf", r.verify_code) for r in finals if (pdf_dir / f"{r.verify_code}.pdf").is_file()}
    lacking = [r.verify_code for r in finals if r.verify_code not in pdfs]
    if lacking:
        raise AdminError(f"no PDF in {pdf_dir} for {', '.join(lacking[:3])}{' ...' if len(lacking) > 3 else ''} ({len(lacking)} of {len(finals)}): every winner needs <CODE>.pdf")
    if pdf_dir.is_dir():
        stray = sorted(p.name for p in pdf_dir.glob("*.pdf") if p.stem not in pdfs)
        if stray:
            raise AdminError(f"{', '.join(stray[:3])}{' ...' if len(stray) > 3 else ''} in {pdf_dir} belongs to no certificate of the list: remove it, so nothing is published by accident")
    wins = [r for r in finals if r.category == "ACH"]
    apps = [r for r in finals if r.category == "APP"]
    orgs = [r for r in rows if r.category == "ORG"]
    organisers = (f" and {len(orgs)} organisers' certificates (record, verify page and PDF each)" if organisers_live
                  else f" and {len(orgs)} organiser(s) (record only: an organiser has no page)")
    lines = [f"ADD {len(wins)} winners' and {len(apps)} finalists' certificates (record, verify page and PDF each)" + organisers
             + (f"; {already} of them are already in the record, so only the live files are made to match" if already else "") + ":"]
    for r in rows:
        lines.append(f"  {r.verify_code}  " + (f"{r.name} (organiser)" if r.category == "ORG" else f"{r.username}, studio {r.studio_name}, place {codes.ordinal(r.studio_rank)}"))
    lines.append("No other file of the live site changes; the real record is backed up first.")
    plan = "\n".join(lines)
    if dry_run or not _confirm(plan, assume_yes):
        return Result(False, plan, "", codes=[r.verify_code for r in rows])
    items = [(r.verify_code, "-", f"{r.category} {r.name}" if r.category == "ORG" else f"{r.category} place {r.studio_rank}: {r.username} / {r.studio_name}",
              _sha(pdfs[r.verify_code]) if r.verify_code in pdfs else "-") for r in rows]
    expect = {f"c/{r.verify_code}.{ext}" for r in finals for ext in ("html", "pdf")}
    changed = _apply(cfg, action="add", code="add", mutate=_insert_rows(rows), pdf=None, pdfs=pdfs, expect_changed=set(), expect_added=expect, expect_removed=set(),
                     old="-", new=f"{len(rows)} certificates", who=who or who_am_i(),
                     check_page={r.verify_code: [r.name] if r.category == "ORG" else [r.username, r.studio_name] for r in finals}, log_items=items)
    return Result(True, plan, "", changed, [r.verify_code for r in rows])


def edit_many(cfg, rows_path, pdf_dir, *, dry_run: bool = False, assume_yes: bool = False, who: str | None = None) -> Result:
    """Apply a corrected LIST: the same file `add` took, with the real names and studios typed in. Every entry must match its record in everything but the name and
    the studio (the code, the category, the place, the date and where it came from); the entries whose name or studio differ are corrected, in one checked step,
    each with its new PDF (<pdf-dir>/<CODE>.pdf, made by `verify pdfs` from the same list). Entries that already match are left alone."""
    try:
        rows = achievers.read_rows(rows_path)
    except achievers.RowsError as exc:
        raise AdminError(str(exc)) from None
    _require_current_schema(cfg)
    held = _held(cfg)
    conn = _ro(cfg)
    try:
        have = {c: tuple(r) for c, *r in conn.execute(f"select verify_code, {_SAME} from credentials")}
    finally:
        conn.close()
    finals = [r for r in rows if r.category in FINALS]
    live = Path(cfg["LIVE"])
    if not (live / "build.json").is_file():
        raise AdminError(f"{live} is not a published site (no build.json)")
    live_digests = json.loads((live / "build.json").read_text(encoding="utf-8")).get("files", {})

    def live_is_behind(r: store.Credential) -> bool:
        """The record holds this entry's name and studio, but the live files do not show them (or no longer match build.json): an earlier run stopped half way."""
        shown = live / "c" / f"{r.verify_code}.html"
        if not shown.is_file():
            raise AdminError(f"{r.verify_code} has no page on the live site: new certificates are added with `cert-admin add`")
        text = shown.read_text(encoding="utf-8")
        if site.e(r.username) not in text or site.e(r.studio_name) not in text:
            return True
        files = [live / "c" / f"{r.verify_code}.{ext}" for ext in ("html", "pdf")]
        return any(not f.is_file() or live_digests.get(f"c/{f.name}") != site._file_digest(f) for f in files)

    changes = []                                       # (entry, name in the record now, studio in the record now, only the live files are behind)
    for r in rows:
        rec = have.get(r.verify_code)
        if r.category == "ORG":
            if rec != _as_recorded(r):
                if _organisers_published(cfg):
                    raise AdminError(f"{r.verify_code} (an organiser) is not as the record holds it: a published organiser's certificate is changed with `cert-admin publish-organisers`, not here")
                raise AdminError(f"{r.verify_code} (an organiser) is not as the record holds it: organisers are not changed here")
            continue
        if rec is None:
            raise AdminError(f"{r.verify_code} is not in the record: new certificates are added with `cert-admin add`")
        if r.verify_code in held:
            raise AdminError(f"{r.verify_code} is held back and not published: there is nothing live to correct")
        if rec[7] != "valid":
            raise AdminError(f"{r.verify_code} is {rec[7]}: only a valid certificate can be changed")
        if (rec[0], rec[1], rec[2], rec[6]) != (r.category, r.issue_date, r.source_ref, r.studio_rank):
            raise AdminError(f"{r.verify_code}: only the name and the studio may differ from the record, but its category, place, date or source do. Nothing was changed.")
        if (rec[4], rec[5]) != (r.username, r.studio_name):
            changes.append((r, rec[4], rec[5], False))
        elif live_is_behind(r):
            changes.append((r, rec[4], rec[5], True))
    if not changes:
        raise AdminError("nothing to change: every name and studio in the list is already what the record holds, and the live pages show them")
    pdf_dir = Path(pdf_dir)
    if not pdf_dir.is_dir():
        raise AdminError(f"no such folder: {pdf_dir} (it holds <CODE>.pdf for every certificate that changes)")
    designs = _designs(cfg)
    for cat in sorted({r.category for r, *_ in changes}):
        if cat not in designs:
            raise AdminError(f"this server has no design for {cat} certificates ({DESIGN_SETTING[cat]}): the live site cannot be checked without it")
    pdfs, lacking = {}, []
    for r, *_ in changes:
        path = pdf_dir / f"{r.verify_code}.pdf"
        if path.is_file():
            pdfs[r.verify_code] = read_certificate_pdf(path, r.verify_code)
        else:
            lacking.append(r.verify_code)
    if lacking:
        raise AdminError(f"no PDF in {pdf_dir} for {', '.join(lacking[:3])}{' ...' if len(lacking) > 3 else ''} ({len(lacking)} of {len(changes)}): every corrected certificate needs <CODE>.pdf")
    listed = {r.verify_code for r in finals}
    stray = sorted(p.name for p in pdf_dir.glob("*.pdf") if p.stem not in pdfs
                   and not (p.stem in listed and (live / "c" / p.name).is_file() and (live / "c" / p.name).read_bytes() == p.read_bytes()))      # in place already: not a stray
    if stray:
        raise AdminError(f"{', '.join(stray[:3])}{' ...' if len(stray) > 3 else ''} in {pdf_dir} is the certificate of a name that does not change: remove it, so nothing is replaced by accident")
    lines = [f"CORRECT {len(changes)} of {len(finals)} certificates (the others already match the record; the code, the place, the date and the QR code of each stay):"]
    for r, was_name, was_studio, behind in changes:
        lines.append(f"  {r.verify_code}  {was_name!r}, studio {was_studio!r}  ->  {r.username!r}, studio {r.studio_name!r}"
                     + ("  [already in the record: an earlier run stopped half way, only the live files are made to match]" if behind else ""))
    lines.append("Each gets its new PDF and page; no other file of the live site changes; the real record is backed up first.")
    plan = "\n".join(lines)
    if dry_run or not _confirm(plan, assume_yes):
        return Result(False, plan, "", codes=[r.verify_code for r, *_ in changes])

    def mutate(conn: sqlite3.Connection) -> None:
        for r, *_ in changes:
            _set_names(r.verify_code, r.username, r.studio_name)(conn)

    expect = {f"c/{r.verify_code}.{ext}" for r, *_ in changes for ext in ("html", "pdf")}
    items = [(r.verify_code, f"{was_name} / {was_studio}", f"{r.username} / {r.studio_name}", _sha(pdfs[r.verify_code])) for r, was_name, was_studio, _ in changes]
    changed = _apply(cfg, action="edit", code="edit-many", mutate=mutate, pdf=None, pdfs=pdfs, expect_changed=expect, expect_removed=set(), old="-", new=f"{len(changes)} certificates",
                     who=who or who_am_i(), check_page={r.verify_code: [r.username, r.studio_name] for r, *_ in changes}, log_items=items)
    return Result(True, plan, "", changed, [r.verify_code for r, *_ in changes])


def _set_organisers(changes: dict[str, str]):
    """The ONLY change a publication makes to the record: the organisers whose certificate shows a different name get that name, and the flag that says the
    organisers are published is set. The code, the date and the source of every record stay."""
    def run(conn: sqlite3.Connection) -> None:
        for code, name in changes.items():
            n = conn.execute("update credentials set name = ? where verify_code = ? and category = 'ORG' and status = 'valid'", (name, code)).rowcount
            if n != 1:
                raise AdminError(f"{code}: {n} records changed instead of one: refused")
        conn.execute("insert or replace into meta (key, value) values (?, '1')", (ORG_FLAG,))
    return run


def publish_organisers(cfg, rows_path, pdf_dir, *, dry_run: bool = False, assume_yes: bool = False, who: str | None = None) -> Result:
    """Publish the organisers' certificates, or bring them up to a corrected list. The certificates are the designer's: <pdf-dir>/<CODE>.pdf, one single-page PDF
    each, titled with its own code. The list (the same file format `add` takes) holds EVERY organiser of the record with the name printed on his certificate. Each
    entry must match its record in everything but the name; where the name differs the record is corrected to the certificate's, in the same checked step that
    adds the page and the PDF. The first run publishes all of them (and sets the flag that makes every later build of the site include the organisers); a later
    run changes only the organisers whose name differs or whose live files are behind, so it is also how a name is corrected."""
    try:
        rows = achievers.read_rows(rows_path)
    except achievers.RowsError as exc:
        raise AdminError(str(exc)) from None
    if not rows:
        raise AdminError("the list holds no organisers")
    notorg = [r.verify_code for r in rows if r.category != "ORG"]
    if notorg:
        raise AdminError(f"{', '.join(notorg[:3])} is not an organiser: this list is for organisers only (winners and finalists are published with `cert-admin add`)")
    once = {r.verify_code for r in rows}
    if len(once) != len(rows):
        raise AdminError("an organiser is in the list twice")
    _require_current_schema(cfg)
    held = _held(cfg)
    conn = _ro(cfg)
    try:
        have = {c: tuple(r) for c, *r in conn.execute(f"select verify_code, {_SAME} from credentials where category = 'ORG'")}
        flagged = _flag_set(conn)
    finally:
        conn.close()
    names_in_record = {c: r[3] for c, r in have.items()}
    for r in rows:
        if r.verify_code in held:
            raise AdminError(f"{r.verify_code} is on the held-back list of this server: it is not published, so it is not in this list")
        rec = have.get(r.verify_code)
        if rec is None:
            raise AdminError(f"{r.verify_code} is not an organiser of the record: new organisers are added with `cert-admin add`")
        if rec[7] != "valid":
            raise AdminError(f"{r.verify_code} is {rec[7]}: only a valid certificate is published")
        mine = _as_recorded(r)
        if rec[:3] + rec[4:] != mine[:3] + mine[4:]:
            raise AdminError(f"{r.verify_code}: only the name may differ from the record, but its date or its source does. Nothing was changed.")
    left_out = sorted(c for c, rec in have.items() if rec[7] == "valid" and c not in held and c not in once)
    if left_out:
        raise AdminError(f"the list leaves out {', '.join(left_out[:3])}{' ...' if len(left_out) > 3 else ''} ({len(left_out)} organisers of the record): it must hold every "
                         "organiser, so that none is published or corrected by accident")
    live = Path(cfg["LIVE"])
    if not (live / "build.json").is_file():
        raise AdminError(f"{live} is not a published site (no build.json)")
    live_digests = json.loads((live / "build.json").read_text(encoding="utf-8")).get("files", {})
    if "ORG" not in _designs(cfg):
        raise AdminError(f"this server has no design for ORG certificates (TEMPLATE_ORG = {cfg.get('TEMPLATE_ORG', '?')}): install it with tools/ops/cert-admin-update.sh")

    def behind(r: store.Credential) -> bool:
        """The live files are not the certificate's: no page or no PDF yet, a page that does not show the name, or a file that is not the one build.json holds."""
        files = [live / "c" / f"{r.verify_code}.{ext}" for ext in ("html", "pdf")]
        if not all(f.is_file() for f in files):
            return True
        if site.e(r.name) not in files[0].read_text(encoding="utf-8"):
            return True
        return any(live_digests.get(f"c/{f.name}") != site._file_digest(f) for f in files)

    pending = [r for r in rows if names_in_record[r.verify_code] != r.name or behind(r)]
    if not pending:
        raise AdminError("nothing to change: every name in the list is already what the record holds, and the live pages and PDFs are the organisers' certificates")
    pdf_dir = Path(pdf_dir)
    if not pdf_dir.is_dir():
        raise AdminError(f"no such folder: {pdf_dir} (it holds <CODE>.pdf for every organiser who is published or corrected)")
    pdfs, lacking = {}, []
    for r in pending:
        path = pdf_dir / f"{r.verify_code}.pdf"
        if path.is_file():
            pdfs[r.verify_code] = read_certificate_pdf(path, r.verify_code)
        else:
            lacking.append(r.verify_code)
    if lacking:
        raise AdminError(f"no PDF in {pdf_dir} for {', '.join(lacking[:3])}{' ...' if len(lacking) > 3 else ''} ({len(lacking)} of {len(pending)}): every organiser who is "
                         "published or corrected needs <CODE>.pdf")
    stray = sorted(p.name for p in pdf_dir.glob("*.pdf") if p.stem not in pdfs
                   and not (p.stem in once and (live / "c" / p.name).is_file() and (live / "c" / p.name).read_bytes() == p.read_bytes()))      # in place already: not a stray
    if stray:
        raise AdminError(f"{', '.join(stray[:3])}{' ...' if len(stray) > 3 else ''} in {pdf_dir} is not the certificate of an organiser who is published or corrected now "
                         "(a code that is not in the list, or an organiser whose name does not change): remove it, so nothing is replaced by accident")
    changes = {r.verify_code: r.name for r in pending if names_in_record[r.verify_code] != r.name}
    first = not flagged
    lines = [f"{'PUBLISH' if first else 'UPDATE'} {len(pending)} organiser certificate(s) of {len(rows)} (page and PDF each; the designer's PDFs are put on the live site as they are):"]
    if changes:
        lines.append(f"{len(changes)} of the {len(rows)} names on the certificates differ from the record: the record is corrected to the certificate's name.")
    if first:
        lines.append("The organisers become part of every later build of the site (a flag in the record).")
    for r in pending:
        if r.verify_code in changes:
            lines.append(f"  {r.verify_code}  {names_in_record[r.verify_code]!r}  ->  {r.name!r}")
        else:
            lines.append(f"  {r.verify_code}  {r.name!r}" + ("" if first else "  [already in the record: an earlier run stopped half way, only the live files are made to match]"))
    lines.append("No other file of the live site changes; the real record is backed up first.")
    plan = "\n".join(lines)
    if dry_run or not _confirm(plan, assume_yes):
        return Result(False, plan, "", codes=[r.verify_code for r in pending])
    expect_added, expect_changed = set(), set()
    for r in pending:
        for ext in ("html", "pdf"):
            (expect_changed if (live / "c" / f"{r.verify_code}.{ext}").is_file() else expect_added).add(f"c/{r.verify_code}.{ext}")
    # an organiser who was withdrawn (with `verify withdraw` on a laptop) is not in the list, but the site shows the notice "this certificate was withdrawn" for every
    # withdrawn or replaced code once organisers are part of it: that page (no name, no PDF) is part of this step
    expect_added |= {f"c/{c}.html" for c, rec in have.items() if rec[7] != "valid" and c not in held and not (live / "c" / f"{c}.html").is_file()}
    items = [(r.verify_code, names_in_record[r.verify_code], r.name, _sha(pdfs[r.verify_code])) for r in pending]
    changed = _apply(cfg, action="publish-organisers", code="publish-organisers", mutate=_set_organisers(changes), pdf=None, pdfs=pdfs, expect_changed=expect_changed,
                     expect_added=expect_added, expect_removed=set(), old="-", new=f"{len(pending)} certificates", who=who or who_am_i(),
                     check_page={r.verify_code: [r.name] for r in pending}, log_items=items)
    return Result(True, plan, "", changed, [r.verify_code for r in pending])


def upgrade_db(cfg, who: str | None = None) -> str:
    """Bring the credentials database on the platform to schema 3 (the top five studios are winners), once. Backs it up first; the live site is not touched."""
    master = Path(cfg["MASTER"])
    if not master.is_file():
        raise AdminError(f"no credentials database at {master}")
    who = who or who_am_i()
    with _locked(cfg, who):
        if _schema_of(cfg) == store.SCHEMA_VERSION:
            return f"{master} is already schema {store.SCHEMA_VERSION}: nothing to do"
        backup = _backup(cfg, "upgrade-db")
        try:
            message = store.upgrade(master)
        except store.StoreError as exc:
            raise AdminError(str(exc)) from None
        _log(cfg, who, "upgrade-db", "-", "schema 2", f"schema {store.SCHEMA_VERSION}", "-", backup.name)
        return message + f". Backup: {backup.name}. Now run: cert-admin selftest"


def status(cfg) -> str:
    lines = []
    try:
        conn = _ro(cfg)
        try:
            lines.append("database: " + ", ".join(f"{c} {s} {n}" for c, s, n in conn.execute("select category, status, count(*) from credentials group by 1, 2")))
            lines.append("integrity: " + conn.execute("pragma integrity_check").fetchone()[0])
            lines.append("organisers: " + ("published" if _flag_set(conn) else "not published (they are in the record only)"))
        finally:
            conn.close()
    except AdminError as exc:
        lines.append(f"database: {exc}")
    bj = Path(cfg["LIVE"]) / "build.json"
    if bj.is_file():
        counts = json.loads(bj.read_text(encoding="utf-8")).get("counts", {})
        lines.append(f"live site: {counts.get('pdf', '?')} PDFs, valid {counts.get('valid')}, withdrawn {counts.get('withdrawn')}")
    else:
        lines.append(f"live site: no build.json in {cfg['LIVE']}")
    lines.append("held back: " + (", ".join(sorted(_held(cfg))) or "none"))
    lines.append("a correction is running: " + ("YES (lock file " + str(Path(cfg["WORK"]) / ".cert-admin.lock") + ")" if (Path(cfg["WORK"]) / ".cert-admin.lock").exists() else "no"))
    log = Path(cfg["LOG"])
    last = log.read_text(encoding="utf-8").splitlines()[-5:] if log.is_file() else []
    lines.append("last changes:" + ("" if last else " none"))
    lines += ["  " + ln.replace("\t", "  ") for ln in last]
    return "\n".join(lines)


# ------------------------------------------------------------------ the command line

def main(argv=None) -> int:
    os.umask(0o002)  # what is written here is shared with the others who may correct certificates (the group)
    prefer_to_be_stopped_first()
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="cert-admin", description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help=f"the settings file (default {CONF_PATH})")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="what is on the platform and what was done last")
    sub.add_parser("selftest", help="check that this server reproduces the live site (run once after the set-up); changes nothing")
    s = sub.add_parser("find", help="look a certificate up")
    s.add_argument("text")
    common = lambda p: (p.add_argument("--dry-run", action="store_true", help="only say what would change"),  # noqa: E731
                        p.add_argument("--yes", action="store_true", help="do not ask"))
    s = sub.add_parser("rename", help="change the name on the record, the page and the PDF")
    s.add_argument("code")
    s.add_argument("name")
    s.add_argument("--pdf", help="the new certificate (a PDF made on your own computer)")
    s.add_argument("--keep-pdf", action="store_true", help="leave the PDF as it is")
    common(s)
    s = sub.add_parser("edit", help="change the NAME and/or the STUDIO of a winner's or finalist's certificate (nothing else of it can change)")
    s.add_argument("code")
    s.add_argument("--name", help="the new name of the holder")
    s.add_argument("--studio", help="the new name of the studio")
    s.add_argument("--pdf", help="the new certificate: made with `python -m l3mon verify pdfs --code CODE --name ... --studio ...` on your own computer")
    common(s)
    s = sub.add_parser("add", help="publish the winners' (and finalists') certificates with their records, and add organisers (record only)")
    s.add_argument("--rows", required=True, help="the list (JSON), the same file `verify pdfs` was given")
    s.add_argument("--pdf-dir", required=True, help="the folder with <CODE>.pdf for every winner and finalist of the list")
    common(s)
    s = sub.add_parser("edit-many", help="apply a corrected list (the real names and studios typed into the list `add` took): every certificate whose name or studio differs is corrected")
    s.add_argument("--rows", required=True, help="the list (JSON) with the corrected names and studios; everything else in it must match the record")
    s.add_argument("--pdf-dir", required=True, help="the folder with <CODE>.pdf for every certificate that changes (made with `verify pdfs` from the same list)")
    common(s)
    s = sub.add_parser("publish-organisers", help="publish the organisers' certificates (the designer's PDFs) with the names printed on them; later, correct a name")
    s.add_argument("--rows", required=True, help="the list (JSON) of EVERY organiser with the name printed on his certificate; everything else in it must match the record")
    s.add_argument("--pdf-dir", required=True, help="the folder with <CODE>.pdf for every organiser who is published or corrected (single pages titled with their own code)")
    common(s)
    sub.add_parser("upgrade-db", help="once: bring the credentials database to schema 3 (the top five studios are winners); keeps a backup")
    s = sub.add_parser("put-pdf", help="replace only the PDF")
    s.add_argument("code")
    s.add_argument("--pdf", required=True)
    common(s)
    s = sub.add_parser("withdraw", help="withdraw a certificate")
    s.add_argument("code")
    s.add_argument("reason")
    common(s)
    a = ap.parse_args(argv)
    try:
        cfg = load_config(a.config)
        if a.cmd == "status":
            print(status(cfg))
        elif a.cmd == "selftest":
            print(selftest(cfg))
        elif a.cmd == "find":
            rows = find(cfg, a.text)
            for r in rows:
                place = f"  place {codes.ordinal(r['rank'])}" if r["rank"] else ""
                print(f"{r['code']}  {r['status']:9} {r['name']!r}  studio {r['studio']!r}{place}" + (f"   [{r['note']}]" if r["note"] else ""))
            print(f"{len(rows)} found")
        elif a.cmd == "upgrade-db":
            print(upgrade_db(cfg))
        else:
            if a.cmd == "rename":
                res = rename(cfg, a.code, a.name, a.pdf, dry_run=a.dry_run, assume_yes=a.yes, keep_pdf=a.keep_pdf)
            elif a.cmd == "edit":
                res = edit(cfg, a.code, name=a.name, studio=a.studio, pdf_path=a.pdf, dry_run=a.dry_run, assume_yes=a.yes)
            elif a.cmd == "add":
                res = add(cfg, a.rows, a.pdf_dir, dry_run=a.dry_run, assume_yes=a.yes)
            elif a.cmd == "edit-many":
                res = edit_many(cfg, a.rows, a.pdf_dir, dry_run=a.dry_run, assume_yes=a.yes)
            elif a.cmd == "publish-organisers":
                res = publish_organisers(cfg, a.rows, a.pdf_dir, dry_run=a.dry_run, assume_yes=a.yes)
            elif a.cmd == "put-pdf":
                res = put_pdf(cfg, a.code, a.pdf, dry_run=a.dry_run, assume_yes=a.yes)
            else:
                res = withdraw(cfg, a.code, a.reason, dry_run=a.dry_run, assume_yes=a.yes)
            if res.applied:
                shown = res.changed if len(res.changed) <= 8 else [*res.changed[:6], f"... and {len(res.changed) - 6} more files"]
                links = "\n".join(f"  {cfg['BASE_URL']}/{c}" for c in (res.codes or [res.code])[:5]) + ("\n  ..." if len(res.codes) > 5 else "")
                print(f"DONE: {res.plan}\nchanged on the platform: {', '.join(shown)}\nlook at it:\n{links}")
            elif a.dry_run:
                print(f"LOOK ONLY, nothing was changed:\n{res.plan}")
            else:
                print("Nothing was changed.")
    except (AdminError, store.StoreError, site.SiteError, certificate.CertificateError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
