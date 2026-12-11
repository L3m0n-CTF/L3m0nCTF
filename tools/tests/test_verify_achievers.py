"""The finals certificates, laptop side (tools/l3mon/verify/achievers.py, certificate.qr_text, `verify pdfs`): the list of winners is read strictly, a
PDF is made for each with the QR code READ BACK and compared with the certificate's own address before it is printed, and only the name and the
studio can differ between the first print and a corrected one: the code, the place, the date and the QR code stay."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from finals_fixtures import ACH_DESIGN, ORG_ROW, finals_rows, title_for, title_pdf

from l3mon import cli
from l3mon.verify import achievers, certificate, qr, qr_read, site, store

BASE = "https://verify.example.test"


def write_rows(tmp_path: Path, rows, name="rows.json") -> Path:
    p = tmp_path / name
    p.write_text(json.dumps(rows), encoding="utf-8")
    return p


def template(tmp_path: Path) -> certificate.Template:
    p = tmp_path / "ach.svg"
    p.write_text(ACH_DESIGN, encoding="utf-8")
    return certificate.load(p)


def qr_path(html: str) -> str:
    return re.search(r'viewBox="0 0 (\d+) \1"[^>]*>.*?<path d="([^"]+)"', html, re.S).group(2)


# ------------------------------------------------------------------ the list of winners

def test_a_list_of_winners_and_an_organiser_is_read_into_records(tmp_path):
    rows = achievers.read_rows(write_rows(tmp_path, finals_rows() + [ORG_ROW]))
    assert len(rows) == 9 and all(isinstance(r, store.Credential) for r in rows)
    first, org = rows[0], rows[-1]
    assert (first.verify_code, first.category, first.studio_rank, first.event_name, first.role) == ("L3M0N26-ACH-CCCCC", "ACH", 1, "L3m0n CTF 2026 Finals", "Winner")
    assert (org.category, org.name, org.username, org.studio_rank) == ("ORG", "Test Organiser", None, None)
    assert [r.studio_rank for r in rows[:8]] == [1, 1, 1, 1, 2, 2, 2, 2]       # four members share a place


def break_row(**changes):
    def apply(rows):
        rows[0] = {**rows[0], **changes}
        return rows
    return apply


def drop_key(key):
    def apply(rows):
        rows[0] = {k: v for k, v in rows[0].items() if k != key}
        return rows
    return apply


BAD_LISTS = {
    "not a list": lambda rows: {"rows": rows},
    "an entry that is not an object": lambda rows: rows + ["L3M0N26-ACH-QQQQQ"],
    "an unknown key": break_row(rank=1),
    "no studio": drop_key("studio_name"),
    "no username": drop_key("username"),
    "no date": drop_key("issue_date"),
    "no source": drop_key("source_ref"),
    "a participant code": break_row(verify_code="L3M0N26-PAR-QQQQQ", category="PAR"),
    "a code of another category": break_row(verify_code="L3M0N26-APP-QQQQQ"),
    "a code that is not one": break_row(verify_code="l3m0n26-ach-ccccc"),
    "a short code": break_row(verify_code="L3M0N26-ACH-CCCC"),
    "an unknown category": break_row(category="XYZ"),
    "place 0": break_row(studio_rank=0),
    "place 6 for a winner": break_row(studio_rank=6),
    "a place that is a text": break_row(studio_rank="1"),
    "a place that is true": break_row(studio_rank=True),
    "a name with a tab": break_row(username="Ada\tLovelace"),
    "a name with braces": break_row(username="{{CODE}}"),
    "an empty name": break_row(username="   "),
    "a name of 61 characters": break_row(username="x" * 61),
    "a studio with a line break": break_row(studio_name="Dummy\nStudio"),
    "a date that is not a date": break_row(issue_date="2026-13-40"),
    "a date written the other way": break_row(issue_date="12/12/2026"),
    "an organiser with a username": lambda rows: rows + [{**ORG_ROW, "username": "x"}],
    "an organiser without a name": lambda rows: rows + [{k: v for k, v in ORG_ROW.items() if k != "name"}],
    "a finalist in a winner's place": lambda rows: rows + [{**rows[0], "verify_code": "L3M0N26-APP-QQQQQ", "category": "APP", "source_ref": "finals:x", "studio_rank": 5}],
    "the same code twice": lambda rows: rows + [dict(rows[0])],
    "the same person twice": lambda rows: rows + [{**rows[0], "verify_code": "L3M0N26-ACH-QQQQQ"}],
    "the same five letters in two categories": lambda rows: rows + [{**rows[0], "verify_code": "L3M0N26-APP-CCCCC", "category": "APP", "source_ref": "finals:y", "studio_rank": 6}],
    "more than 500 entries": lambda rows: [{**rows[0], "verify_code": f"L3M0N26-ACH-{'B' * 5}", "source_ref": f"finals:{n}"} for n in range(501)],
}


@pytest.mark.parametrize("kind", list(BAD_LISTS))
def test_a_list_that_is_not_right_is_refused_with_a_reason(tmp_path, kind):
    with pytest.raises(achievers.RowsError):
        achievers.read_rows(write_rows(tmp_path, BAD_LISTS[kind](finals_rows())))


def test_a_file_that_is_not_json_or_does_not_exist_is_refused(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("[{", encoding="utf-8")
    with pytest.raises(achievers.RowsError, match="JSON"):
        achievers.read_rows(bad)
    with pytest.raises(achievers.RowsError, match="no such file"):
        achievers.read_rows(tmp_path / "nope.json")
    huge = tmp_path / "huge.json"
    huge.write_text("[" + " " * (2 * 1024 * 1024) + "]", encoding="utf-8")
    with pytest.raises(achievers.RowsError, match="large"):
        achievers.read_rows(huge)


def test_a_finalist_row_is_accepted_from_the_sixth_place(tmp_path):
    rows = finals_rows() + [{"verify_code": "L3M0N26-APP-QQQQQ", "category": "APP", "issue_date": "2026-12-12", "source_ref": "finals:app:1", "username": "Some One",
                             "studio_name": "Others", "studio_rank": 6}]
    assert achievers.read_rows(write_rows(tmp_path, rows))[-1].category == "APP"


# ------------------------------------------------------------------ the title inside a printed PDF

def test_the_title_chrome_writes_into_a_certificate_is_read_back():
    assert achievers.pdf_title(title_pdf("L3M0N26-ACH-CCCCC")) == "Certificate of Achievement · L3m0n CTF 2026 · L3M0N26-ACH-CCCCC"


def test_a_title_in_a_plain_text_string_is_read_too():
    assert achievers.pdf_title(b"%PDF-1.4\n1 0 obj\n<< /Title (Certificate \\(copy\\) L3M0N26-ACH-CCCCC) >>\nendobj\n%%EOF\n") == "Certificate (copy) L3M0N26-ACH-CCCCC"


def test_a_title_written_with_octal_escapes_is_read_back():
    """PDF text strings may write any character as \\ddd (pypdf writes the dot as \\267 and every hyphen as \\055): a certificate saved by an editor still names its code."""
    data = b"%PDF-1.4\n1 0 obj\n<< /Title (Certificate of Recognition \\267 L3m0n CTF 2026 \\267 L3M0N26\\055ORG\\0557K3WQ) >>\nendobj\n%%EOF\n"
    assert achievers.pdf_title(data) == "Certificate of Recognition \u00b7 L3m0n CTF 2026 \u00b7 L3M0N26-ORG-7K3WQ"


def test_an_octal_escape_takes_one_to_three_digits_and_no_more():
    data = b"%PDF-1.4\n1 0 obj\n<< /Title (\\53 \\1011 \\0053 \\8) >>\nendobj\n%%EOF\n"
    assert achievers.pdf_title(data) == "+ A1 \x053 8"


def test_a_utf16_title_written_with_octal_escapes_is_read_back():
    data = b"%PDF-1.4\n1 0 obj\n<< /Title (\\376\\377\\000L\\0003\\000M\\0000\\000N\\000\\055\\000O) >>\nendobj\n%%EOF\n"
    assert achievers.pdf_title(data) == "L3M0N-O"


def test_a_pdf_without_a_title_has_none():
    assert achievers.pdf_title(b"%PDF-1.4\n%%EOF\n") is None


# ------------------------------------------------------------------ the QR code, read back

def values_of(row: store.Credential) -> dict:
    return certificate.fields(row, BASE, site.human_date)


def test_the_qr_code_in_a_filled_design_is_read_back_as_the_certificates_own_address(tmp_path):
    t = template(tmp_path)
    for row in achievers.read_rows(write_rows(tmp_path, finals_rows())):
        assert certificate.qr_text(certificate.fill(t, values_of(row))) == f"{BASE}/{row.verify_code}"


def test_a_qr_code_that_points_to_another_certificate_is_caught(tmp_path):
    t = template(tmp_path)
    a, b = achievers.read_rows(write_rows(tmp_path, finals_rows()))[:2]
    values = values_of(a)
    values["URL"] = f"{BASE}/{b.verify_code}"
    filled = certificate.fill(t, values)
    assert certificate.qr_text(filled) == f"{BASE}/{b.verify_code}" != f"{BASE}/{a.verify_code}"      # it reads back as what it really is
    with pytest.raises(certificate.CertificateError, match="QR"):
        certificate.check_qr(filled, f"{BASE}/{a.verify_code}")


def test_a_design_with_no_qr_code_cannot_be_checked():
    with pytest.raises(certificate.CertificateError, match="QR"):
        certificate.qr_text("<svg><text>no code here</text></svg>")


def test_a_damaged_qr_code_does_not_read_back(tmp_path):
    t = template(tmp_path)
    row = achievers.read_rows(write_rows(tmp_path, finals_rows()))[0]
    filled = certificate.fill(t, values_of(row))
    path = qr_path(filled)
    damaged = filled.replace(path, path[: len(path) // 2])
    assert damaged != filled
    with pytest.raises(certificate.CertificateError, match="QR"):
        certificate.qr_text(damaged)


# ------------------------------------------------------------------ the PDFs

class Printer:
    def __init__(self):
        self.jobs = {}

    def __call__(self, code, html, iso):
        self.jobs[code] = (html, iso)
        return title_pdf(code, f"made for {code}")


def make(tmp_path, rows=None, out_name="out", **kw):
    rows = rows or achievers.read_rows(write_rows(tmp_path, finals_rows()))
    printer = kw.pop("printer", None) or Printer()
    out = tmp_path / out_name
    made = achievers.make_pdfs(rows, template(tmp_path), out, base_url=BASE, printer=printer, **kw)
    return made, printer, out


def test_a_pdf_is_made_for_every_winner_named_by_its_code(tmp_path):
    made, printer, out = make(tmp_path)
    assert sorted(made) == sorted(f"L3M0N26-ACH-{s}" for s in ["CCCCC", "DDDDD", "FFFFF", "GGGGG", "HHHHH", "JJJJJ", "KKKKK", "LLLLL"])
    for code, path in made.items():
        assert path == out / f"{code}.pdf" and path.read_bytes() == title_pdf(code, f"made for {code}")
    assert sorted(p.name for p in out.iterdir()) == sorted(f"{c}.pdf" for c in made)


def test_every_pdf_is_printed_with_the_title_the_site_gives_and_every_qr_code_points_to_its_own_certificate(tmp_path):
    made, printer, _ = make(tmp_path)
    for code in made:
        html, iso = printer.jobs[code]
        assert site.print_title("ACH", code) in html
        assert certificate.qr_text(html) == f"{BASE}/{code}" and iso == "2026-12-12"
    assert site.print_title("ACH", "L3M0N26-ACH-CCCCC") == title_for("L3M0N26-ACH-CCCCC")


def test_the_site_uses_the_same_title_for_the_pdfs_it_prints(tmp_path):
    db = tmp_path / "c.sqlite"
    conn = store.connect(db, create=True)
    for row in achievers.read_rows(write_rows(tmp_path, finals_rows()))[:1]:
        store.insert(conn, row)
    conn.close()
    seen = []
    site.build(db, tmp_path / "site", base_url=BASE, certificates={"ACH": template(tmp_path)}, printer=lambda code, html, iso: seen.append(html) or title_pdf(code))
    assert site.print_title("ACH", "L3M0N26-ACH-CCCCC") in seen[0]


def test_a_certificate_shows_the_name_the_studio_the_place_and_the_code(tmp_path):
    made, printer, _ = make(tmp_path)
    html, _ = printer.jobs["L3M0N26-ACH-LLLLL"]
    for text in ("Barbara Liskov", "Dummy Studio 2", "2nd", "L3M0N26-ACH-LLLLL", "12 December 2026"):
        assert text in html


def test_only_some_winners_can_be_made(tmp_path):
    made, printer, out = make(tmp_path, only=["L3M0N26-ACH-DDDDD", "L3M0N26-ACH-LLLLL"])
    assert sorted(made) == ["L3M0N26-ACH-DDDDD", "L3M0N26-ACH-LLLLL"] and sorted(printer.jobs) == sorted(made)
    assert sorted(p.name for p in out.iterdir()) == ["L3M0N26-ACH-DDDDD.pdf", "L3M0N26-ACH-LLLLL.pdf"]


def test_a_code_that_is_not_in_the_list_or_is_an_organisers_is_refused(tmp_path):
    rows = achievers.read_rows(write_rows(tmp_path, finals_rows() + [ORG_ROW]))
    for code in ("L3M0N26-ACH-QQQQQ", "L3M0N26-ORG-XQ7R2", "nonsense"):
        with pytest.raises(achievers.RowsError, match=re.escape(code)):
            make(tmp_path, rows=rows, only=[code])
    assert not (tmp_path / "out").exists()


def test_the_organiser_in_the_list_gets_no_pdf_here(tmp_path):
    rows = achievers.read_rows(write_rows(tmp_path, finals_rows() + [ORG_ROW]))
    made, printer, _ = make(tmp_path, rows=rows)
    assert len(made) == 8 and "L3M0N26-ORG-XQ7R2" not in printer.jobs


def test_a_corrected_name_and_studio_change_only_those_two_things_and_the_qr_code_stays(tmp_path):
    rows = achievers.read_rows(write_rows(tmp_path, finals_rows()))
    _, first, _ = make(tmp_path, rows=rows, only=["L3M0N26-ACH-DDDDD"])
    _, second, _ = make(tmp_path, rows=rows, out_name="again", only=["L3M0N26-ACH-DDDDD"], name="Neo Anderson", studio="Zion Crew")
    one, two = first.jobs["L3M0N26-ACH-DDDDD"][0], second.jobs["L3M0N26-ACH-DDDDD"][0]
    assert "Grace Hopper" in one and "Dummy Studio 1" in one
    assert "Neo Anderson" in two and "Zion Crew" in two and "Grace Hopper" not in two and "Dummy Studio 1" not in two
    assert qr_path(one) == qr_path(two)                                                       # the same code: the very same QR code
    assert certificate.qr_text(two) == f"{BASE}/L3M0N26-ACH-DDDDD"
    for kept in ("L3M0N26-ACH-DDDDD", "1st", "12 December 2026"):                              # the code, the place and the date do not move
        assert kept in one and kept in two
    assert second.jobs["L3M0N26-ACH-DDDDD"][1] == first.jobs["L3M0N26-ACH-DDDDD"][1] == "2026-12-12"


def test_a_name_only_keeps_the_studio_and_a_studio_only_keeps_the_name(tmp_path):
    rows = achievers.read_rows(write_rows(tmp_path, finals_rows()))
    _, p, _ = make(tmp_path, rows=rows, only=["L3M0N26-ACH-CCCCC"], name="Ada King")
    html = p.jobs["L3M0N26-ACH-CCCCC"][0]
    assert "Ada King" in html and "Dummy Studio 1" in html
    _, p, _ = make(tmp_path, rows=rows, out_name="out1", only=["L3M0N26-ACH-CCCCC"], studio="New Studio")
    html = p.jobs["L3M0N26-ACH-CCCCC"][0]
    assert "New Studio" in html and "Ada Lovelace" in html


def test_a_new_name_is_for_one_certificate_only_and_must_be_printable(tmp_path):
    rows = achievers.read_rows(write_rows(tmp_path, finals_rows()))
    with pytest.raises(achievers.RowsError, match="one"):
        make(tmp_path, rows=rows, name="Neo Anderson")
    with pytest.raises(achievers.RowsError, match="one"):
        make(tmp_path, rows=rows, only=["L3M0N26-ACH-CCCCC", "L3M0N26-ACH-DDDDD"], studio="X")
    for bad in ("", "x" * 61, "{{CODE}}", "tab\there"):
        with pytest.raises(achievers.RowsError):
            make(tmp_path, rows=rows, only=["L3M0N26-ACH-CCCCC"], name=bad)
    assert not (tmp_path / "out").exists()


def test_a_name_with_markup_is_shown_as_text_and_the_qr_code_still_reads(tmp_path):
    rows = achievers.read_rows(write_rows(tmp_path, finals_rows()))
    _, p, _ = make(tmp_path, rows=rows, only=["L3M0N26-ACH-CCCCC"], name="<b>Lê Quốc</b> & 제임스")
    html = p.jobs["L3M0N26-ACH-CCCCC"][0]
    assert "&lt;b&gt;Lê Quốc&lt;/b&gt; &amp; 제임스" in html and "<b>Lê" not in html
    assert certificate.qr_text(html) == f"{BASE}/L3M0N26-ACH-CCCCC"


def test_a_qr_code_that_does_not_point_to_its_certificate_stops_the_printing_before_any_pdf_exists(tmp_path, monkeypatch):
    real = certificate.fields

    def wrong(c, base_url, human_date):
        v = real(c, base_url, human_date)
        v["URL"] = f"{base_url}/L3M0N26-ACH-QQQQQ"
        return v

    monkeypatch.setattr(certificate, "fields", wrong)
    printer = Printer()
    with pytest.raises(certificate.CertificateError, match="QR"):
        make(tmp_path, printer=printer)
    assert printer.jobs == {} and not (tmp_path / "out").exists()


def test_a_check_only_run_reads_every_qr_code_and_prints_nothing(tmp_path):
    def never(code, html, iso):
        raise AssertionError("nothing is printed")

    made, _, out = make(tmp_path, printer=never, check_only=True)
    assert len(made) == 8 and all(v is None for v in made.values()) and not out.exists()


def test_every_place_of_a_full_finals_list_reads_back_its_own_address(tmp_path):
    suffixes = [a + b + c + d + e for a in "BC" for b in "DF" for c in "GH" for d in "JK" for e in "LM"][:20]
    rows = [{"verify_code": f"L3M0N26-ACH-{s}", "category": "ACH", "issue_date": "2026-12-12", "source_ref": f"finals:dummy:{n + 1:02d}", "username": f"Dummy Achiever {n + 1:02d}",
             "studio_name": f"Dummy Studio {n // 4 + 1}", "studio_rank": n // 4 + 1} for n, s in enumerate(suffixes)]
    made, printer, _ = make(tmp_path, rows=achievers.read_rows(write_rows(tmp_path, rows)))
    assert len(made) == 20 and {r["studio_rank"] for r in rows} == {1, 2, 3, 4, 5}
    for code, (html, _) in printer.jobs.items():
        assert certificate.qr_text(html) == f"{BASE}/{code}" and len(code) == len("L3M0N26-ACH-CCCCC")
    assert len({qr_path(html) for html, _ in printer.jobs.values()}) == 20          # twenty different symbols


def test_the_qr_symbol_on_the_certificate_is_exactly_the_symbol_of_that_certificates_address(tmp_path):
    t = template(tmp_path)
    for row in achievers.read_rows(write_rows(tmp_path, finals_rows()))[:3]:
        filled = certificate.fill(t, values_of(row))
        m = qr.matrix(f"{BASE}/{row.verify_code}")
        drawn = qr_read.grid_from_path(qr_path(filled), len(m))
        assert drawn == ["".join("1" if module else "0" for module in line) for line in m]


# ------------------------------------------------------------------ the command: python -m l3mon verify pdfs

def test_the_command_checks_and_prints_through_the_one_printer(tmp_path, monkeypatch, capsys):
    design = tmp_path / "ach.svg"
    design.write_text(ACH_DESIGN, encoding="utf-8")
    rows = write_rows(tmp_path, finals_rows() + [ORG_ROW])
    got = {}

    def render(jobs, **kw):
        got.update(jobs)
        return {code: title_pdf(code) for code in jobs}

    monkeypatch.setattr(certificate, "render", render)
    out = tmp_path / "pdfs"
    assert cli.main(["verify", "pdfs", "--template", str(design), "--rows", str(rows), "--out", str(out), "--base-url", BASE, "--code", "L3M0N26-ACH-DDDDD",
                     "--name", "Neo Anderson", "--studio", "Zion Crew"]) == 0
    assert list(got) == ["L3M0N26-ACH-DDDDD"] and (out / "L3M0N26-ACH-DDDDD.pdf").is_file()
    said = capsys.readouterr().out
    assert "L3M0N26-ACH-DDDDD" in said and "QR" in said and "Neo Anderson" in said


def test_the_command_refuses_a_name_for_many_certificates_and_a_bad_list(tmp_path, capsys):
    design = tmp_path / "ach.svg"
    design.write_text(ACH_DESIGN, encoding="utf-8")
    rows = write_rows(tmp_path, finals_rows())
    assert cli.main(["verify", "pdfs", "--template", str(design), "--rows", str(rows), "--out", str(tmp_path / "o"), "--name", "Neo"]) == 1
    assert cli.main(["verify", "pdfs", "--template", str(design), "--rows", str(tmp_path / "missing.json"), "--out", str(tmp_path / "o")]) == 1
    assert not (tmp_path / "o").exists()


def test_the_command_can_only_check(tmp_path, capsys):
    design = tmp_path / "ach.svg"
    design.write_text(ACH_DESIGN, encoding="utf-8")
    rows = write_rows(tmp_path, finals_rows())
    assert cli.main(["verify", "pdfs", "--template", str(design), "--rows", str(rows), "--out", str(tmp_path / "o"), "--base-url", BASE, "--check-only"]) == 0
    assert not (tmp_path / "o").exists() and "8" in capsys.readouterr().out
