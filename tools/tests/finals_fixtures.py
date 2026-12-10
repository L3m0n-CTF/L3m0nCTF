"""What the finals-certificate tests share (test_verify_achievers.py, test_cert_admin_finals.py): a small winners' design, a list of winners (two places of
four members), one organiser, and a PDF that carries the title Chrome writes into every certificate the tool prints."""
from __future__ import annotations

from test_cert_admin import pdf

ACH_DESIGN = """<svg xmlns="http://www.w3.org/2000/svg" width="297mm" height="210mm" viewBox="0 0 1123 794">
<text id="holder" x="400" y="300" font-size="40">{{NAME}}</text>
<text x="561" y="360" font-size="20">{{STUDIO}} · {{RANK}}</text>
<text x="60" y="760" font-size="14">{{CODE}} · {{DATE}}</text>
<rect id="qr" x="900" y="600" width="120" height="120" data-dark="#000000" data-light="#ffffff"/>
</svg>
"""
SUFFIXES = ["CCCCC", "DDDDD", "FFFFF", "GGGGG", "HHHHH", "JJJJJ", "KKKKK", "LLLLL"]
PEOPLE = ["Ada Lovelace", "Grace Hopper", "Alan Turing", "Linus Torvalds", "Margaret Hamilton", "Dennis Ritchie", "Ken Thompson", "Barbara Liskov"]
ORG_CODE = "L3M0N26-ORG-XQ7R2"
ORG_ROW = {"verify_code": ORG_CODE, "category": "ORG", "issue_date": "2026-12-12", "source_ref": "org:test organiser", "name": "Test Organiser"}


def finals_rows() -> list[dict]:
    """Eight winners: two places of four (a team's four members share a place)."""
    return [{"verify_code": f"L3M0N26-ACH-{s}", "category": "ACH", "issue_date": "2026-12-12", "source_ref": f"finals:dummy:{n + 1:02d}",
             "username": PEOPLE[n], "studio_name": f"Dummy Studio {n // 4 + 1}", "studio_rank": n // 4 + 1} for n, s in enumerate(SUFFIXES)]


def title_for(code: str, cert: str = "Certificate of Achievement") -> str:
    return f"{cert} · L3m0n CTF 2026 · {code}"


def title_pdf(code: str, label: str = "first", title: str | None = None, pages: int = 1) -> bytes:
    """A one-page PDF that names its certificate the way a printed one does: /Title as UTF-16 in hex."""
    hexed = "FEFF" + (title or title_for(code)).encode("utf-16-be").hex().upper()
    return pdf(label, pages=pages, extra=b"9 0 obj\n<< /Title <" + hexed.encode() + b"> /Producer (Skia/PDF m158) >>\nendobj\n")
