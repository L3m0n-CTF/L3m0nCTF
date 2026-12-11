"""cert-admin for the FINALS certificates (winners, ACH; finalists, APP): publishing the issued ones in one safe step, and changing a name or a studio later
(tools/l3mon/verify/admin.py; docs/runbooks/22-verify-portal.md "The finals certificates").

What must hold, on top of everything test_cert_admin.py asks of a participant correction:
  * `add` puts exactly the new pages and PDFs on the live site (and build.json), never touches another file, and stores the records in the same step;
  * `edit` changes the name and the studio and NOTHING else of a record: the code, the place, the date and the status stay, so the QR code on the certificate
    keeps pointing to the same page; the PDF it takes must name the same code;
  * whatever is refused is refused before a single file or record is written; a run that stops half way is finished by running it again;
  * after each of them the server still reproduces the live site (selftest), so the NEXT correction is checked against a truthful build.json.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from finals_fixtures import ACH_DESIGN, ORG_CODE, ORG_ROW, finals_rows, title_for, title_pdf
from test_cert_admin import HELD, ORG, PAR, pdf, sha, tree, world  # noqa: F401  (world is a fixture)
from test_verify_codes_store import _schema_2

from l3mon.verify import admin, codes


@pytest.fixture
def finals(world, tmp_path):  # noqa: F811
    template = world.private / "ach-template.svg"
    template.write_text(ACH_DESIGN, encoding="utf-8")
    world.cfg["TEMPLATE_ACH"] = str(template)
    rows = finals_rows()
    rows_file = tmp_path / "rows.json"
    rows_file.write_text(json.dumps(rows + [ORG_ROW]), encoding="utf-8")
    pdfs = tmp_path / "pdfs"
    pdfs.mkdir()
    for r in rows:
        (pdfs / f"{r['verify_code']}.pdf").write_bytes(title_pdf(r["verify_code"], "first"))
    return SimpleNamespace(w=world, cfg=world.cfg, live=world.live, master=world.master, rows=rows, rows_file=rows_file, pdfs=pdfs, tmp=tmp_path,
                           codes=[r["verify_code"] for r in rows], template=template)


def do_add(f, **kw):
    return admin.add(f.cfg, f.rows_file, f.pdfs, assume_yes=True, who="superior", **kw)


@pytest.fixture
def published(finals):
    do_add(finals)
    return finals


def state(f):
    return tree(f.live), sha(f.master)


def nothing_written(f):
    return not Path(f.cfg["BACKUPS"]).exists() and not Path(f.cfg["LOG"]).exists() and [p.name for p in Path(f.cfg["WORK"]).iterdir()] == []


def record(f, code):
    c = sqlite3.connect(f.master)
    try:
        cur = c.execute("select * from credentials where verify_code = ?", (code,))
        return dict(zip([d[0] for d in cur.description], cur.fetchone()))
    finally:
        c.close()


def page(f, code):
    return (f.live / "c" / f"{code}.html").read_text(encoding="utf-8")


def new_pdf_for(f, code, label="corrected"):
    p = f.tmp / "edit.pdf"
    p.write_bytes(title_pdf(code, label))
    return p


# ------------------------------------------------------------------ settings

def test_the_settings_know_the_designs_of_the_winners_and_the_finalists(tmp_path):
    cfg = admin.load_config(tmp_path / "missing.conf")
    assert cfg["TEMPLATE_ACH"] == "/etc/l3mon/verify/private/ach-template.svg" and cfg["TEMPLATE_APP"] == "/etc/l3mon/verify/private/app-template.svg"
    conf = tmp_path / "cert-admin.conf"
    conf.write_text("TEMPLATE_ACH=/x/ach.svg\n", encoding="utf-8")
    assert admin.load_config(conf)["TEMPLATE_ACH"] == "/x/ach.svg"


# ------------------------------------------------------------------ add: the winners go live in one safe step

def test_a_look_at_an_add_changes_nothing_and_says_what_would_happen(finals):
    before = state(finals)
    r = do_add(finals, dry_run=True)
    assert r.applied is False and "8" in r.plan and "organiser" in r.plan and "Dummy Studio 1" in r.plan
    assert state(finals) == before and nothing_written(finals)


def test_an_add_puts_exactly_the_new_pages_and_pdfs_on_the_live_site(finals):
    before = tree(finals.live)
    r = do_add(finals)
    after = tree(finals.live)
    new = {f"c/{c}.html" for c in finals.codes} | {f"c/{c}.pdf" for c in finals.codes}
    assert set(after) - set(before) == new and not set(before) - set(after)
    assert {k for k in before if after[k] != before[k]} == {"build.json"}                  # every file that was there is byte for byte what it was
    assert set(r.changed) == new | {"build.json"}
    for code in finals.codes:
        assert (finals.pdfs / f"{code}.pdf").read_bytes() == (finals.live / "c" / f"{code}.pdf").read_bytes()    # their files, exactly
    files = json.loads((finals.live / "build.json").read_text(encoding="utf-8"))
    assert all(after[k] == v for k, v in files["files"].items() if k != "build.json")
    assert set(finals.codes) <= set(files["certificates"]) and len(files["certificates"]) == 3 + 8


def test_every_new_page_shows_the_name_the_studio_the_place_and_the_date_and_links_its_pdf(finals):
    do_add(finals)
    for r in finals.rows:
        p = page(finals, r["verify_code"])
        for text in (r["username"], r["studio_name"], codes.ordinal(r["studio_rank"]), "12 December 2026", f"/{r['verify_code']}/certificate.pdf", "Winner"):
            assert text in p, (r["verify_code"], text)


def test_the_records_are_stored_in_the_same_step_and_the_organiser_is_kept_private(finals):
    do_add(finals)
    c = sqlite3.connect(finals.master)
    try:
        assert dict(c.execute("select category, count(*) from credentials group by 1").fetchall()) == {"ACH": 8, "ORG": 2, "PAR": 4}
        assert c.execute("select count(*) from credentials where category = 'ACH' and studio_rank = 1").fetchone()[0] == 4     # four members share a place
        assert c.execute("select name, issue_date, source_ref from credentials where verify_code = ?", (ORG_CODE,)).fetchone() == ("Test Organiser", "2026-12-12", "org:test organiser")
    finally:
        c.close()
    assert not (finals.live / "c" / f"{ORG_CODE}.html").exists()                           # organisers are in the record, never on the site


def test_after_an_add_the_server_still_reproduces_the_live_site(finals):
    do_add(finals)
    out = admin.selftest(finals.cfg)
    assert "OK" in out and "11 PDFs" in out


def test_a_server_that_lacks_the_winners_design_notices_when_the_live_site_has_winners(finals):
    do_add(finals)
    finals.cfg["TEMPLATE_ACH"] = str(finals.tmp / "missing.svg")
    with pytest.raises(admin.AdminError, match="ACH"):
        admin.selftest(finals.cfg)


def test_a_server_whose_winners_design_differs_is_stopped_before_it_could_touch_other_certificates(published):
    published.template.write_text(ACH_DESIGN.replace('font-size="40"', 'font-size="41"'), encoding="utf-8")
    with pytest.raises(admin.AdminError):
        admin.selftest(published.cfg)
    before = state(published)
    with pytest.raises(admin.AdminError):
        admin.edit(published.cfg, published.codes[0], name="Someone Else", pdf_path=new_pdf_for(published, published.codes[0]), assume_yes=True)
    assert state(published) == before


def test_an_add_is_backed_up_and_logged_for_every_certificate(finals):
    do_add(finals)
    backups = list(Path(finals.cfg["BACKUPS"]).glob("credentials-*.sqlite"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("select count(*) from credentials where category in ('ACH', 'ORG') and verify_code <> ?", (ORG,)).fetchone()[0] == 0     # the state before
    old.close()
    lines = [ln for ln in Path(finals.cfg["LOG"]).read_text(encoding="utf-8").splitlines() if "\tadd\t" in ln]
    assert len(lines) == 9 and all("superior" in ln for ln in lines)
    ach = [ln for ln in lines if "ACH-" in ln]
    assert len(ach) == 8 and all(sha(finals.pdfs / f"{c}.pdf")[:64] in ln for ln in ach for c in [re.search(r"L3M0N26-ACH-[A-Z]{5}", ln).group(0)])


def test_the_same_add_run_again_changes_nothing_more(published):
    before = state(published)
    do_add(published)
    assert state(published) == before


def test_an_add_that_stopped_while_swapping_the_files_is_finished_by_running_it_again(finals, monkeypatch):
    real, calls = os.replace, {"n": 0}

    def flaky(src, dst, *a, **k):
        calls["n"] += 1
        if calls["n"] == 5:
            raise OSError("the disk went away")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(admin.AdminError, match="HALF UPDATED"):
        do_add(finals)
    assert not [p.name for p in finals.live.rglob("*") if ".new-" in p.name]
    monkeypatch.undo()
    do_add(finals)
    after = tree(finals.live)
    assert all(f"c/{c}.html" in after and f"c/{c}.pdf" in after for c in finals.codes)
    files = json.loads((finals.live / "build.json").read_text(encoding="utf-8"))
    assert all(after[k] == v for k, v in files["files"].items() if k != "build.json") and set(finals.codes) <= set(files["certificates"])
    c = sqlite3.connect(finals.master)
    assert c.execute("select count(*) from credentials where category = 'ACH'").fetchone()[0] == 8                  # not twice
    c.close()
    assert "OK" in admin.selftest(finals.cfg)
    assert [p.name for p in Path(finals.cfg["WORK"]).iterdir()] == []


def test_an_add_whose_build_fails_leaves_the_record_and_the_site_as_they_were(finals):
    Path(finals.cfg["SPONSORS"], "sponsors.json").write_text("{this is not json", encoding="utf-8")
    before = state(finals)
    with pytest.raises(admin.AdminError):
        do_add(finals)
    assert state(finals) == before and nothing_written(finals)


def break_row(index, **changes):
    """Change one entry of the rows file; if its code changes, its PDF moves with it, so that only the row can be what is wrong."""
    def apply(f):
        rows = json.loads(f.rows_file.read_text(encoding="utf-8"))
        old = rows[index]["verify_code"]
        rows[index] = {**rows[index], **changes}
        f.rows_file.write_text(json.dumps(rows), encoding="utf-8")
        new = rows[index]["verify_code"]
        if new != old:
            (f.pdfs / f"{old}.pdf").unlink()
            (f.pdfs / f"{new}.pdf").write_bytes(title_pdf(new))
    return apply


def with_pdf(index, data):
    return lambda f: (f.pdfs / f"{f.codes[index]}.pdf").write_bytes(data)


ADD_REFUSALS = {
    "a missing pdf": lambda f: (f.pdfs / f"{f.codes[3]}.pdf").unlink(),
    "a pdf that belongs to no row": lambda f: (f.pdfs / "L3M0N26-ACH-QQQQQ.pdf").write_bytes(title_pdf("L3M0N26-ACH-QQQQQ")),
    "another certificates pdf": lambda f: (f.pdfs / f"{f.codes[0]}.pdf").write_bytes(title_pdf(f.codes[1])),
    "a pdf that names no certificate": with_pdf(2, pdf("untitled")),
    "a pdf with a script": with_pdf(2, title_pdf("L3M0N26-ACH-FFFFF").replace(b"%%EOF", b"<< /S /JavaScript /JS (x) >>\n%%EOF")),
    "a pdf of two pages": with_pdf(2, title_pdf("L3M0N26-ACH-FFFFF", pages=2)),
    "a code whose five letters a participant has": break_row(0, verify_code="L3M0N26-ACH-BCDFG"),
    "a participant row": break_row(0, verify_code="L3M0N26-PAR-QQQQQ", category="PAR"),
    "a place that is not a winner's": break_row(0, studio_rank=7),
    "a name with braces": break_row(0, username="{{CODE}}"),
    "a studio of 61 characters": break_row(0, studio_name="x" * 61),
    "a finalist when there is no finalists' design": break_row(0, verify_code="L3M0N26-APP-QQQQQ", category="APP", studio_rank=6),
}


@pytest.mark.parametrize("kind", list(ADD_REFUSALS))
def test_an_add_that_is_not_right_is_refused_before_anything_is_written(finals, kind):
    ADD_REFUSALS[kind](finals)
    before = state(finals)
    with pytest.raises(admin.AdminError):
        do_add(finals)
    assert state(finals) == before and nothing_written(finals), kind


def test_an_add_cannot_change_a_record_that_exists(published):
    break_row(0, username="Someone Else")(published)
    before = state(published)
    with pytest.raises(admin.AdminError, match="already"):
        do_add(published)
    assert state(published) == before


def test_an_add_refuses_a_database_that_is_not_up_to_date_and_says_how_to_bring_it_up(finals, tmp_path):
    old = tmp_path / "old.sqlite"
    _schema_2(old).close()
    finals.cfg["MASTER"] = str(old)
    before = tree(finals.live)
    with pytest.raises(admin.AdminError, match="upgrade"):
        do_add(finals)
    assert tree(finals.live) == before and nothing_written(finals)


def test_every_command_on_a_database_that_is_not_up_to_date_says_how_to_bring_it_up_and_changes_nothing(finals, tmp_path, capsys):
    cfg = old_master(finals, tmp_path)
    before = tree(finals.live)
    code = PAR[0][0]
    for call in (lambda: admin.selftest(cfg), lambda: admin.rename(cfg, code, "X Y", new_pdf_for(finals, code), assume_yes=True),
                 lambda: admin.withdraw(cfg, code, "test", assume_yes=True), lambda: admin.put_pdf(cfg, code, new_pdf_for(finals, code), assume_yes=True)):
        with pytest.raises(admin.AdminError, match="upgrade-db"):
            call()
    assert tree(finals.live) == before and not Path(cfg["BACKUPS"]).exists()
    conf = tmp_path / "old.conf"
    conf.write_text("\n".join(f"{k}={v}" for k, v in cfg.items()) + "\n", encoding="utf-8")
    assert admin.main(["--config", str(conf), "selftest"]) == 1
    assert "upgrade-db" in capsys.readouterr().err


def test_without_yes_an_add_asks_and_a_no_changes_nothing(finals, monkeypatch):
    before = state(finals)
    monkeypatch.setattr("builtins.input", lambda prompt="": "no")
    r = admin.add(finals.cfg, finals.rows_file, finals.pdfs)
    assert r.applied is False and state(finals) == before


# ------------------------------------------------------------------ edit: the name and the studio, nothing else

def test_a_look_at_an_edit_changes_nothing(published):
    before = state(published)
    code = published.codes[1]
    r = admin.edit(published.cfg, code, name="Neo Anderson", studio="Zion Crew", pdf_path=new_pdf_for(published, code), dry_run=True)
    assert r.applied is False and "Neo Anderson" in r.plan and "Grace Hopper" in r.plan and "Zion Crew" in r.plan
    assert state(published) == before


@pytest.mark.parametrize("who", [1, 5], ids=["a winner of the first place", "a winner of the second place"])
def test_an_edit_changes_the_name_and_the_studio_on_the_record_the_page_and_the_pdf_and_nothing_else(published, who):
    code = published.codes[who]
    place = codes.ordinal(record(published, code)["studio_rank"])
    before, rec = tree(published.live), record(published, code)
    up = new_pdf_for(published, code)
    r = admin.edit(published.cfg, code, name="Neo Anderson", studio="Zion Crew", pdf_path=up, assume_yes=True, who="superior")
    after = tree(published.live)
    assert {k for k in after if after[k] != before.get(k)} == {f"c/{code}.html", f"c/{code}.pdf", "build.json"} and set(after) == set(before)
    assert set(r.changed) == {f"c/{code}.html", f"c/{code}.pdf", "build.json"}
    assert (published.live / "c" / f"{code}.pdf").read_bytes() == up.read_bytes()
    now = record(published, code)
    assert {k for k in now if now[k] != rec[k]} == {"username", "studio_name"}               # the code, the place, the date, the status: untouched
    assert (now["username"], now["studio_name"]) == ("Neo Anderson", "Zion Crew")
    p = page(published, code)
    assert "Neo Anderson" in p and "Zion Crew" in p and "Grace Hopper" not in p and "Dummy Studio 1" not in p
    assert place in p and "12 December 2026" in p and code in p and f"/{code}/certificate.pdf" in p
    for other in published.codes:
        if other != code:
            assert page(published, other) == (published.live / "c" / f"{other}.html").read_text(encoding="utf-8")
    files = json.loads((published.live / "build.json").read_text(encoding="utf-8"))["files"]
    assert all(after[k] == v for k, v in files.items() if k != "build.json")


def test_only_the_name_or_only_the_studio_can_be_changed(published):
    a, b = published.codes[0], published.codes[5]
    admin.edit(published.cfg, a, name="Ada King", pdf_path=new_pdf_for(published, a), assume_yes=True)
    assert (record(published, a)["username"], record(published, a)["studio_name"]) == ("Ada King", "Dummy Studio 1")
    admin.edit(published.cfg, b, studio="New Studio", pdf_path=new_pdf_for(published, b), assume_yes=True)
    assert (record(published, b)["username"], record(published, b)["studio_name"]) == ("Dennis Ritchie", "New Studio")


def test_an_edit_that_changes_nothing_asked_is_refused(published):
    with pytest.raises(admin.AdminError, match="--name"):
        admin.edit(published.cfg, published.codes[0], pdf_path=new_pdf_for(published, published.codes[0]), assume_yes=True)


def test_an_edit_needs_the_new_certificate(published):
    with pytest.raises(admin.AdminError, match="--pdf"):
        admin.edit(published.cfg, published.codes[0], name="Ada King", assume_yes=True)


def test_an_edit_is_backed_up_and_logged_with_the_old_and_the_new_values(published):
    code = published.codes[2]
    up = new_pdf_for(published, code)
    admin.edit(published.cfg, code, name="Neo Anderson", studio="Zion Crew", pdf_path=up, assume_yes=True, who="superior")
    # the edit's backup is the one named after the certificate; picking "the last by name" fails when the add and the edit run in the same second
    # (a code sorts before the word "add"), which a fast machine does and a slow one does not
    backups = list(Path(published.cfg["BACKUPS"]).glob(f"credentials-*-{code}.sqlite"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("select username, studio_name from credentials where verify_code = ?", (code,)).fetchone() == ("Alan Turing", "Dummy Studio 1")
    old.close()
    line = [ln for ln in Path(published.cfg["LOG"]).read_text(encoding="utf-8").splitlines() if "\tedit\t" in ln][-1]
    for text in ("superior", code, "Alan Turing", "Dummy Studio 1", "Neo Anderson", "Zion Crew", sha(up)):
        assert text in line


def test_after_an_edit_the_server_still_reproduces_the_live_site(published):
    code = published.codes[2]
    admin.edit(published.cfg, code, name="Neo Anderson", studio="Zion Crew", pdf_path=new_pdf_for(published, code), assume_yes=True)
    assert "OK" in admin.selftest(published.cfg)
    admin.edit(published.cfg, code, name="Neo A. Anderson", pdf_path=new_pdf_for(published, code, "again"), assume_yes=True)       # and the next edit is checked against it
    assert "OK" in admin.selftest(published.cfg)


EDIT_REFUSALS = {
    "a participant": (PAR[0][0], {}),
    "an organiser": (ORG_CODE, {}),
    "a held back code": (HELD, {}),
    "a code that is not in the record": ("L3M0N26-ACH-QQQQQ", {}),
    "text that is not a code": ("not-a-code", {}),
    "an empty name": (None, {"name": "   "}),
    "a name of 61 characters": (None, {"name": "x" * 61}),
    "a name with braces": (None, {"name": "{{CODE}}"}),
    "a name with a tab": (None, {"name": "a\tb"}),
    "an empty studio": (None, {"studio": ""}),
    "a studio with a line break": (None, {"studio": "a\nb"}),
}


@pytest.mark.parametrize("kind", list(EDIT_REFUSALS))
def test_an_edit_that_is_not_right_is_refused_before_anything_is_written(published, kind):
    code, args = EDIT_REFUSALS[kind]
    code = code or published.codes[0]
    up = new_pdf_for(published, code if codes.CODE_RE.match(code) else published.codes[0])
    before = state(published)
    backups = sorted(Path(published.cfg["BACKUPS"]).glob("*"))
    log = Path(published.cfg["LOG"]).read_text(encoding="utf-8")
    with pytest.raises(admin.AdminError):
        admin.edit(published.cfg, code, pdf_path=up, assume_yes=True, **(args or {"name": "X Y"}))
    assert state(published) == before and sorted(Path(published.cfg["BACKUPS"]).glob("*")) == backups
    assert Path(published.cfg["LOG"]).read_text(encoding="utf-8") == log


def test_an_edit_that_brings_the_pdf_of_another_certificate_is_refused(published):
    a, b = published.codes[0], published.codes[1]
    before = state(published)
    with pytest.raises(admin.AdminError, match=re.escape(a)):
        admin.edit(published.cfg, a, name="Neo Anderson", pdf_path=new_pdf_for(published, b), assume_yes=True)
    assert state(published) == before


@pytest.mark.parametrize("data", [pdf("untitled"), title_pdf("L3M0N26-ACH-CCCCC", pages=2), title_pdf("L3M0N26-ACH-CCCCC").replace(b"%%EOF", b"<< /S /Launch >>\n%%EOF")])
def test_an_edit_whose_pdf_is_not_a_plain_titled_one_page_certificate_is_refused(published, data):
    p = published.tmp / "bad.pdf"
    p.write_bytes(data)
    before = state(published)
    with pytest.raises(admin.AdminError):
        admin.edit(published.cfg, "L3M0N26-ACH-CCCCC", name="Neo Anderson", pdf_path=p, assume_yes=True)
    assert state(published) == before


def test_a_withdrawn_winner_cannot_be_edited(published):
    admin.withdraw(published.cfg, published.codes[0], "disqualified", assume_yes=True)
    with pytest.raises(admin.AdminError, match="valid"):
        admin.edit(published.cfg, published.codes[0], name="Neo Anderson", pdf_path=new_pdf_for(published, published.codes[0]), assume_yes=True)


def test_an_edit_that_stopped_while_swapping_the_files_is_finished_by_running_it_again(published, monkeypatch):
    code = published.codes[3]
    up = new_pdf_for(published, code)
    real, calls = os.replace, {"n": 0}

    def flaky(src, dst, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("the disk went away")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(admin.AdminError, match="HALF UPDATED"):
        admin.edit(published.cfg, code, name="Neo Anderson", studio="Zion Crew", pdf_path=up, assume_yes=True)
    monkeypatch.undo()
    admin.edit(published.cfg, code, name="Neo Anderson", studio="Zion Crew", pdf_path=up, assume_yes=True)
    assert (published.live / "c" / f"{code}.pdf").read_bytes() == up.read_bytes() and "Neo Anderson" in page(published, code) and "Zion Crew" in page(published, code)
    assert "OK" in admin.selftest(published.cfg)


def test_the_edit_command_has_no_way_to_change_a_code_a_place_or_a_date():
    import inspect
    assert set(inspect.signature(admin.edit).parameters) == {"cfg", "code", "name", "studio", "pdf_path", "dry_run", "assume_yes", "who"}


# ------------------------------------------------------------------ edit-many: the real names of the whole list in one step

def corrected_list(f, changes: dict, name="corrected.json"):
    """The list again with new names/studios for some entries (by index): the file the real winners are typed into after the finals."""
    rows = json.loads(f.rows_file.read_text(encoding="utf-8"))
    for index, (username, studio) in changes.items():
        rows[index] = {**rows[index], "username": username, "studio_name": studio}
    path = f.tmp / name
    path.write_text(json.dumps(rows), encoding="utf-8")
    fixed = f.tmp / "fixed"
    fixed.mkdir(exist_ok=True)
    for index in changes:
        code = rows[index]["verify_code"]
        (fixed / f"{code}.pdf").write_bytes(title_pdf(code, "corrected"))
    return path, fixed


CHANGES = {0: ("Real Winner One", "Real Studio One"), 1: ("Real Winner Two", "Real Studio One"), 5: ("Real Winner Six", "Real Studio Two")}


def test_a_corrected_list_changes_only_the_names_and_studios_that_differ(published):
    before, recs = tree(published.live), {c: record(published, c) for c in published.codes}
    path, fixed = corrected_list(published, CHANGES)
    r = admin.edit_many(published.cfg, path, fixed, assume_yes=True, who="superior")
    after = tree(published.live)
    touched = {published.codes[i] for i in CHANGES}
    expected = {f"c/{c}.{e}" for c in touched for e in ("html", "pdf")} | {"build.json"}
    assert {k for k in after if after[k] != before.get(k)} == expected and set(after) == set(before) and set(r.changed) == expected
    for code in published.codes:
        now = record(published, code)
        if code in touched:
            assert {k for k in now if now[k] != recs[code][k]} == {"username", "studio_name"}
        else:
            assert now == recs[code]
    for i, (username, studio) in CHANGES.items():
        code = published.codes[i]
        assert username in page(published, code) and studio in page(published, code) and finals_rows()[i]["username"] not in page(published, code)
        assert (published.live / "c" / f"{code}.pdf").read_bytes() == (fixed / f"{code}.pdf").read_bytes()
    assert len(list(Path(published.cfg["BACKUPS"]).glob("credentials-*.sqlite"))) == 2                      # one for the add, one for this
    lines = [ln for ln in Path(published.cfg["LOG"]).read_text(encoding="utf-8").splitlines() if "\tedit\t" in ln]
    assert len(lines) == 3 and all("superior" in ln and "Real" in ln for ln in lines)
    assert "OK" in admin.selftest(published.cfg)


def test_a_look_at_a_corrected_list_changes_nothing_and_counts_what_would_change(published):
    path, fixed = corrected_list(published, CHANGES)
    before = state(published)
    r = admin.edit_many(published.cfg, path, fixed, dry_run=True)
    assert r.applied is False and "3 of 8" in r.plan and "Real Winner Six" in r.plan and "Dummy Studio 2" in r.plan
    assert state(published) == before


def test_a_list_with_nothing_new_in_it_is_refused(published):
    with pytest.raises(admin.AdminError, match="nothing"):
        admin.edit_many(published.cfg, published.rows_file, published.tmp / "none", assume_yes=True)


ONE = {0: ("Real Winner One", "Real Studio One")}


def break_entry(index, **changes):
    """A corrected list with one good correction (entry 0) and one entry changed in a way that is not allowed."""
    def make(f):
        path, fixed = corrected_list(f, ONE)
        rows = json.loads(path.read_text(encoding="utf-8"))
        rows[index] = {**rows[index], **changes}
        path.write_text(json.dumps(rows), encoding="utf-8")
        return path, fixed
    return make


def changed_organiser(f):
    path, fixed = corrected_list(f, ONE)
    rows = json.loads(path.read_text(encoding="utf-8"))
    assert rows[-1]["verify_code"] == ORG_CODE                  # the organiser that was added with the winners
    rows[-1] = {**rows[-1], "name": "Someone Else"}
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path, fixed


def missing_pdf(f):
    path, fixed = corrected_list(f, ONE)
    (fixed / f"{f.codes[0]}.pdf").unlink()
    return path, fixed


def pdf_of_an_unchanged_certificate(f):
    path, fixed = corrected_list(f, ONE)
    (fixed / f"{f.codes[3]}.pdf").write_bytes(title_pdf(f.codes[3], "an older printout"))        # not the one that is live: it would put old data back
    return path, fixed


def pdf_of_another_certificate(f):
    path, fixed = corrected_list(f, ONE)
    (fixed / f"{f.codes[0]}.pdf").write_bytes(title_pdf(f.codes[1]))
    return path, fixed


MANY_REFUSALS = {
    "a changed place": break_entry(2, studio_rank=3),
    "a changed date": break_entry(2, issue_date="2026-12-13"),
    "a changed source": break_entry(2, source_ref="finals:somebody:else"),
    "a changed category": break_entry(2, category="APP", studio_rank=7),
    "a code that is not in the record": break_entry(2, verify_code="L3M0N26-ACH-QQQQQ"),
    "a changed organiser": changed_organiser,
    "a name with braces": break_entry(0, username="{{CODE}}"),
    "a studio of 61 characters": break_entry(0, studio_name="x" * 61),
    "a missing pdf": missing_pdf,
    "a pdf of a certificate that does not change": pdf_of_an_unchanged_certificate,
    "another certificates pdf": pdf_of_another_certificate,
}


@pytest.mark.parametrize("kind", list(MANY_REFUSALS))
def test_a_corrected_list_that_is_not_right_is_refused_before_anything_is_written(published, kind):
    path, fixed = MANY_REFUSALS[kind](published)
    before = state(published)
    backups = sorted(Path(published.cfg["BACKUPS"]).glob("*"))
    with pytest.raises(admin.AdminError):
        admin.edit_many(published.cfg, path, fixed, assume_yes=True)
    assert state(published) == before and sorted(Path(published.cfg["BACKUPS"]).glob("*")) == backups, kind


def test_a_withdrawn_winner_in_a_corrected_list_is_refused(published):
    admin.withdraw(published.cfg, published.codes[0], "disqualified", assume_yes=True)
    path, fixed = corrected_list(published, {0: ("Real Winner One", "Real Studio One")})
    with pytest.raises(admin.AdminError, match="valid|withdrawn"):
        admin.edit_many(published.cfg, path, fixed, assume_yes=True)


@pytest.mark.parametrize("stop_at", range(1, 8))
def test_corrections_that_stopped_while_swapping_the_files_are_finished_by_running_the_same_command_again(published, monkeypatch, stop_at):
    """Three certificates change: 3 pages, 3 PDFs and build.json are swapped in (7 steps, build.json last). Whichever step the disk fails at, the record already holds
    the new names, so the same command has to notice that the live files are behind (a page that does not show the name, or a file that no longer matches the
    fingerprint build.json holds for it) and finish them."""
    path, fixed = corrected_list(published, CHANGES)
    real, calls = os.replace, {"n": 0}

    def flaky(src, dst, *a, **k):
        calls["n"] += 1
        if calls["n"] == stop_at:
            raise OSError("the disk went away")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(admin.AdminError, match="HALF UPDATED"):
        admin.edit_many(published.cfg, path, fixed, assume_yes=True)
    monkeypatch.undo()
    look = admin.edit_many(published.cfg, path, fixed, dry_run=True)
    assert look.applied is False and "only the live files are made to match" in look.plan
    admin.edit_many(published.cfg, path, fixed, assume_yes=True)
    for i, (username, studio) in CHANGES.items():
        code = published.codes[i]
        assert username in page(published, code) and studio in page(published, code)
        assert (published.live / "c" / f"{code}.pdf").read_bytes() == (fixed / f"{code}.pdf").read_bytes()
    assert "OK" in admin.selftest(published.cfg)
    with pytest.raises(admin.AdminError, match="nothing"):                                  # and now there is nothing left to do
        admin.edit_many(published.cfg, path, fixed, assume_yes=True)


def test_a_second_correction_with_the_first_ones_pdfs_still_in_the_folder_changes_only_the_new_one(published):
    """The folder is reused: the PDFs of the first correction are still there, identical to the live ones, and must not be taken for strays."""
    path, fixed = corrected_list(published, CHANGES)
    admin.edit_many(published.cfg, path, fixed, assume_yes=True)
    before = tree(published.live)
    later = {**CHANGES, 3: ("Real Winner Four", "Real Studio Two")}
    path2, fixed2 = corrected_list(published, later, name="corrected-again.json")
    for pdf in fixed.glob("*.pdf"):
        (fixed2 / pdf.name).write_bytes(pdf.read_bytes())                    # the same folder as before, with the new certificate added to it
    r = admin.edit_many(published.cfg, path2, fixed2, assume_yes=True)
    code = published.codes[3]
    after = tree(published.live)
    assert {k for k in after if after[k] != before.get(k)} == {f"c/{code}.html", f"c/{code}.pdf", "build.json"} and set(r.codes) == {code}
    assert "Real Winner Four" in page(published, code)
    assert "OK" in admin.selftest(published.cfg)


def test_the_command_line_applies_a_corrected_list(published, capsys):
    path, fixed = corrected_list(published, CHANGES)
    conf = conf_file(published)
    assert admin.main(["--config", conf, "edit-many", "--rows", str(path), "--pdf-dir", str(fixed), "--dry-run"]) == 0
    assert "LOOK ONLY" in capsys.readouterr().out
    assert admin.main(["--config", conf, "edit-many", "--rows", str(path), "--pdf-dir", str(fixed), "--yes"]) == 0
    assert "DONE" in capsys.readouterr().out
    assert admin.main(["--config", conf, "edit-many", "--rows", str(path), "--pdf-dir", str(fixed), "--yes"]) == 1
    assert "nothing" in capsys.readouterr().err


# ------------------------------------------------------------------ the other commands work on the finals certificates too

def test_putting_a_new_pdf_for_a_winner_replaces_only_the_pdf(published):
    code = published.codes[4]
    before = tree(published.live)
    up = new_pdf_for(published, code, "a better layout")
    admin.put_pdf(published.cfg, code, up, assume_yes=True)
    after = tree(published.live)
    assert {k for k in after if after[k] != before.get(k)} == {f"c/{code}.pdf", "build.json"} and (published.live / "c" / f"{code}.pdf").read_bytes() == up.read_bytes()
    assert "OK" in admin.selftest(published.cfg)


def test_a_winners_pdf_that_names_another_certificate_is_refused(published):
    with pytest.raises(admin.AdminError):
        admin.put_pdf(published.cfg, published.codes[4], new_pdf_for(published, published.codes[5]), assume_yes=True)


def test_withdrawing_a_winner_flips_the_page_and_removes_the_pdf(published):
    code = published.codes[6]
    before = tree(published.live)
    admin.withdraw(published.cfg, code, "disqualified", assume_yes=True)
    after = tree(published.live)
    assert set(before) - set(after) == {f"c/{code}.pdf"} and {k for k in after if after[k] != before.get(k)} == {f"c/{code}.html", "build.json"}
    assert "withdrawn" in page(published, code).lower() and "Dennis Ritchie" not in page(published, code) and "Ken Thompson" not in page(published, code)
    assert "OK" in admin.selftest(published.cfg)


def test_a_participant_is_still_renamed_with_rename_and_a_winner_is_edited_not_renamed(published):
    with pytest.raises(admin.AdminError, match="edit"):
        admin.rename(published.cfg, published.codes[0], "Neo Anderson", new_pdf_for(published, published.codes[0]), assume_yes=True)
    with pytest.raises(admin.AdminError, match="rename"):
        admin.edit(published.cfg, PAR[0][0], name="Neo Anderson", pdf_path=published.tmp / "x.pdf", assume_yes=True)


def test_find_shows_the_place_and_the_date_of_a_winner(published):
    rows = admin.find(published.cfg, "Dummy Studio 2")
    assert {r["code"] for r in rows} == {c for c in published.codes[4:]}
    assert all(r["category"] == "ACH" and r["rank"] == 2 and r["issue_date"] == "2026-12-12" for r in rows)
    assert admin.find(published.cfg, "neo.sample")[0]["rank"] is None


# ------------------------------------------------------------------ upgrade-db: schema 2 to schema 3, on the platform

def old_master(f, tmp_path):
    path = tmp_path / "private2" / "credentials.sqlite"
    path.parent.mkdir()
    raw = _schema_2(path)
    raw.execute("INSERT INTO credentials (verify_code, category, event_name, role, username, studio_name, issue_date, source_ref) VALUES "
                "('L3M0N26-PAR-BCDFG', 'PAR', 'L3m0n CTF 2026 Qualifiers', 'Participant', 'neo.sample', 'Byte Bandits', '2026-11-28', 'prelims:user:1')")
    raw.commit()
    raw.close()
    return dict(f.cfg, MASTER=str(path))


def test_the_database_on_the_platform_is_brought_up_to_date_once_with_a_backup(finals, tmp_path):
    cfg = old_master(finals, tmp_path)
    before_site = tree(finals.live)
    out = admin.upgrade_db(cfg, who="superior")
    assert "schema 3" in out
    c = sqlite3.connect(cfg["MASTER"])
    assert c.execute("select value from meta where key = 'schema'").fetchone()[0] == "3" and c.execute("select count(*) from credentials").fetchone()[0] == 1
    c.close()
    assert tree(finals.live) == before_site                                                 # the site is not touched
    assert list(Path(cfg["BACKUPS"]).glob("credentials-*.sqlite")) and Path(cfg["MASTER"] + ".schema2.bak").is_file()
    assert "\tupgrade-db\t" in Path(cfg["LOG"]).read_text(encoding="utf-8")
    assert "already" in admin.upgrade_db(cfg, who="superior")                               # a second run does nothing
    assert [p.name for p in Path(cfg["WORK"]).iterdir()] == []


def test_the_upgrade_is_refused_while_another_run_is_in_progress(finals, tmp_path):
    cfg = old_master(finals, tmp_path)
    lock = Path(cfg["WORK"]) / ".cert-admin.lock"
    lock.write_text("someone else, pid 1", encoding="utf-8")
    with pytest.raises(admin.AdminError, match="running|someone else|lock"):
        admin.upgrade_db(cfg)
    c = sqlite3.connect(cfg["MASTER"])
    assert c.execute("select value from meta where key = 'schema'").fetchone()[0] == "2"
    c.close()


# ------------------------------------------------------------------ the command line

def conf_file(f):
    p = f.tmp / "cert-admin.conf"
    p.write_text("\n".join(f"{k}={v}" for k, v in f.cfg.items()) + "\n", encoding="utf-8")
    return str(p)


def test_the_command_line_adds_edits_and_upgrades(finals, capsys):
    conf = conf_file(finals)
    assert admin.main(["--config", conf, "add", "--rows", str(finals.rows_file), "--pdf-dir", str(finals.pdfs), "--dry-run"]) == 0
    assert "LOOK ONLY" in capsys.readouterr().out
    assert admin.main(["--config", conf, "add", "--rows", str(finals.rows_file), "--pdf-dir", str(finals.pdfs), "--yes"]) == 0
    assert "DONE" in capsys.readouterr().out
    code = finals.codes[0]
    up = new_pdf_for(finals, code)
    assert admin.main(["--config", conf, "edit", code, "--name", "Neo Anderson", "--studio", "Zion Crew", "--pdf", str(up), "--yes"]) == 0
    out = capsys.readouterr().out
    assert "DONE" in out and f"/{code}" in out
    assert admin.main(["--config", conf, "edit", code, "--pdf", str(up), "--yes"]) == 1
    assert "STOP" in capsys.readouterr().err
    assert admin.main(["--config", conf, "find", "Zion"]) == 0
    assert code in capsys.readouterr().out
    assert admin.main(["--config", conf, "upgrade-db"]) == 0
    assert "already" in capsys.readouterr().out
