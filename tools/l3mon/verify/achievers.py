"""The finals certificates (winners ACH, finalists APP): the list of them, and their PDFs made on a laptop with the QR code checked.

    rows.json            a list of entries, one per certificate, with exactly the fields of a record:
                           {"verify_code": "L3M0N26-ACH-BCDFG", "category": "ACH", "issue_date": "2026-12-12", "source_ref": "finals:team:07",
                            "username": "Ada Lovelace", "studio_name": "Studio Name", "studio_rank": 1}       (a winner: place 1 to 5; a finalist: 6 and up)
                           {"verify_code": "L3M0N26-ORG-AB12C", "category": "ORG", "issue_date": "2026-12-12", "source_ref": "org:...", "name": "Full Name"}
    read_rows(path)      reads and checks such a list (the same list `cert-admin add` takes on the platform)
    make_pdfs(...)       fills the winners' design with each entry, READS THE QR CODE BACK and compares it with the certificate's own address, and only then
                         prints <CODE>.pdf (`python -m l3mon verify pdfs`)
    pdf_title(data)      the title inside a printed PDF: every certificate the tool prints is titled with its own code, so the platform can refuse a PDF
                         that was made for another certificate

Only the NAME and the STUDIO of a certificate are ever corrected afterwards: the code, the place and the date are in the record and never change, and the QR code is
drawn from the code, so a corrected certificate carries the very same QR code.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
from pathlib import Path

from . import certificate, codes, site, store

MAX_ROWS = 500
MAX_FILE = 1024 * 1024
ALLOWED = {"verify_code", "category", "issue_date", "source_ref", "name", "username", "studio_name", "studio_rank"}
NEEDED = {"ORG": {"verify_code", "category", "issue_date", "source_ref", "name"},
          "ACH": {"verify_code", "category", "issue_date", "source_ref", "username", "studio_name", "studio_rank"},
          "APP": {"verify_code", "category", "issue_date", "source_ref", "username", "studio_name", "studio_rank"}}
PRINTED = ("ACH", "APP")           # the categories that get a PDF here


class RowsError(ValueError):
    pass


def clean_text(value, what: str) -> str:
    """A name or a studio as it may be printed: 1 to 60 characters, no control character, no braces (a placeholder in a name would be filled in)."""
    if not isinstance(value, str):
        raise ValueError(f"{what} must be text")
    if any(ord(c) < 32 or ord(c) == 127 for c in value) or "{" in value or "}" in value:
        raise ValueError(f"{what} cannot hold a tab, a line break, a control character or braces")
    value = value.strip()
    if not value or len(value) > 60:
        raise ValueError(f"{what} must be 1 to 60 characters")
    return value


def _row(n: int, raw) -> store.Credential:
    where = f"entry {n}"
    if not isinstance(raw, dict):
        raise RowsError(f"{where} is not an object")
    code = raw.get("verify_code")
    if isinstance(code, str):
        where = f"entry {n} ({code})"
    unknown = sorted(set(raw) - ALLOWED)
    if unknown:
        raise RowsError(f"{where}: unknown field {', '.join(unknown)} (allowed: {', '.join(sorted(ALLOWED))})")
    category = raw.get("category")
    if category == "PAR":
        raise RowsError(f"{where}: participant certificates are not added here")
    if category not in NEEDED:
        raise RowsError(f"{where}: the category must be ACH, APP or ORG")
    extra = sorted(set(raw) - NEEDED[category])
    if extra:
        raise RowsError(f"{where}: a {category} entry has no field {', '.join(extra)}")
    missing = sorted(NEEDED[category] - set(raw))
    if missing:
        raise RowsError(f"{where}: missing {', '.join(missing)}")
    if not isinstance(code, str) or not (m := codes.CODE_RE.match(code)) or (m.group(1) or m.group(3)) != category:
        raise RowsError(f"{where}: the code must be a {category} code, like L3M0N26-{category}-BKXQT")
    date = raw["issue_date"]
    try:
        if not isinstance(date, str) or dt.date.fromisoformat(date).isoformat() != date:
            raise ValueError
    except ValueError:
        raise RowsError(f"{where}: the issue date must be written like 2026-12-12") from None
    ref = raw["source_ref"]
    if not isinstance(ref, str) or not ref.strip() or len(ref) > 120 or any(ord(c) < 32 for c in ref):
        raise RowsError(f"{where}: source_ref must be 1 to 120 characters of text")
    try:
        if category == "ORG":
            return store.Credential(verify_code=code, category=category, issue_date=date, source_ref=ref, name=clean_text(raw["name"], "the name"))
        rank = raw["studio_rank"]
        if isinstance(rank, bool) or not isinstance(rank, int):
            raise RowsError(f"{where}: studio_rank must be a whole number")
        if category == "ACH" and not 1 <= rank <= codes.WINNER_PLACES:
            raise RowsError(f"{where}: a winner's place is 1 to {codes.WINNER_PLACES}")
        if category == "APP" and rank <= codes.WINNER_PLACES:
            raise RowsError(f"{where}: a finalist's place is {codes.WINNER_PLACES + 1} or more (places 1 to {codes.WINNER_PLACES} are winners)")
        return store.Credential(verify_code=code, category=category, issue_date=date, source_ref=ref, username=clean_text(raw["username"], "the name"),
                                studio_name=clean_text(raw["studio_name"], "the studio"), studio_rank=rank)
    except ValueError as exc:
        if isinstance(exc, RowsError):
            raise
        raise RowsError(f"{where}: {exc}") from None


def read_rows(path) -> list[store.Credential]:
    p = Path(path)
    if not p.is_file():
        raise RowsError(f"no such file: {p}")
    if p.stat().st_size > MAX_FILE:
        raise RowsError(f"{p.name} is too large for a list of certificates (over {MAX_FILE // 1024} KB)")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise RowsError(f"{p.name} is not valid JSON: {exc}") from None
    if not isinstance(data, list):
        raise RowsError(f"{p.name} must hold a list of entries")
    if len(data) > MAX_ROWS:
        raise RowsError(f"{p.name} holds {len(data)} entries: at most {MAX_ROWS} at a time")
    rows = [_row(n, raw) for n, raw in enumerate(data, 1)]
    seen_code, seen_person, seen_suffix = {}, {}, {}
    for n, r in enumerate(rows, 1):
        for table, key, what in ((seen_code, r.verify_code, "the same code"), (seen_person, (r.category, r.source_ref), "the same source_ref"),
                                 (seen_suffix, r.suffix, "the same five letters")):
            if key in table:
                raise RowsError(f"entry {n} ({r.verify_code}) and entry {table[key]} have {what}")
            table[key] = n
    return rows


# ------------------------------------------------------------------ the title inside a printed PDF

_TITLE = re.compile(rb"/Title\s*(?:<([0-9A-Fa-f\s]*)>|\(((?:[^()\\]|\\.)*)\))")
_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"(": b"(", b")": b")", b"\\": b"\\"}
_ESCAPE = re.compile(rb"\\(?:([0-7]{1,3})|(.))", re.S)


def _unescape(m: re.Match) -> bytes:
    """One backslash escape of a PDF text string: a character as one to three octal digits (`\\267`, `\\055`: what pypdf and most editors write), or a letter escape."""
    octal, other = m.groups()
    return bytes([int(octal, 8) & 0xFF]) if octal else _ESCAPES.get(other, other)


def pdf_title(data: bytes) -> str | None:
    """The /Title of a PDF (as hexadecimal UTF-16 like Chrome writes it, or as a plain string), or None when it has none."""
    m = _TITLE.search(data)
    if not m:
        return None
    if m.group(1) is not None:
        h = re.sub(rb"\s", b"", m.group(1)).decode()
        raw = bytes.fromhex(h + ("0" if len(h) % 2 else ""))
    else:
        raw = _ESCAPE.sub(_unescape, m.group(2))
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    return raw.decode("latin-1")


# ------------------------------------------------------------------ the PDFs

def make_pdfs(rows, template: certificate.Template, out, *, base_url: str = site.BASE_URL, only=None, name: str | None = None, studio: str | None = None,
              check_only: bool = False, browser: str | None = None, printer=None, log=None) -> dict:
    """<CODE>.pdf for the winners (and finalists) in `rows`, or only for the codes in `only`. `name` and `studio` replace those two things of the ONE certificate
    asked for (a correction); nothing else of it can differ. Every QR code is read back and compared with its certificate's address BEFORE anything is printed,
    and nothing is written when any of them is wrong. Returns {code: path} (the path is None for check_only)."""
    base_url = base_url.rstrip("/")
    by_code = {r.verify_code: r for r in rows}
    wanted = list(only) if only else [r.verify_code for r in rows if r.category in PRINTED]
    for code in wanted:
        if code not in by_code:
            raise RowsError(f"{code} is not in the list")
        if by_code[code].category not in PRINTED:
            raise RowsError(f"{code} is a {by_code[code].category} certificate: only winners (ACH) and finalists (APP) are made here")
    if name is not None or studio is not None:
        if len(wanted) != 1:
            raise RowsError("a new name or studio is for ONE certificate: give exactly one --code")
        try:
            name = clean_text(name, "the name") if name is not None else None
            studio = clean_text(studio, "the studio") if studio is not None else None
        except ValueError as exc:
            raise RowsError(str(exc)) from None
    jobs, shown = {}, {}
    for code in wanted:
        row = by_code[code]
        if name is not None:
            row = _with(row, username=name)
        if studio is not None:
            row = _with(row, studio_name=studio)
        values = certificate.fields(row, base_url, site.human_date)
        filled = certificate.fill(template, values)
        certificate.check_qr(filled, f"{base_url}/{code}")                    # reads the symbol back: a QR that points anywhere else stops everything
        for text in (values["NAME"], values["STUDIO"], code):
            if html.escape(text, quote=True) not in filled:
                raise certificate.CertificateError(f"the design does not show {text!r} for {code}: it needs {{{{NAME}}}}, {{{{STUDIO}}}} and {{{{CODE}}}}")
        jobs[code] = (certificate.print_page(template, filled, site.print_title(row.category, code)), row.issue_date)
        shown[code] = row
    if check_only:
        return {code: None for code in jobs}
    out = Path(out)
    if log:
        log(f"Printing {len(jobs)} certificate(s)...")
    pdfs = certificate.render(jobs, browser=browser, **({"printer": printer} if printer is not None else {}))
    out.mkdir(parents=True, exist_ok=True)
    made = {}
    for code, data in sorted(pdfs.items()):
        path = out / f"{code}.pdf"
        path.write_bytes(data)
        made[code] = path
    return made


def _with(row: store.Credential, **changes) -> store.Credential:
    data = {k: getattr(row, k) for k in store.COLUMNS if k != "id"}
    data.update(changes)
    return store.Credential(**data)
