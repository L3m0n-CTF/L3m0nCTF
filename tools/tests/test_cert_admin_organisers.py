"""cert-admin for the ORGANISERS' certificates (tools/l3mon/verify/admin.py `publish-organisers`; docs/runbooks/22-verify-portal.md "The organisers' certificates").

Until they are published, an organiser is a record in the private database and nothing else (no page, no PDF). Publishing is ONE checked step, like the winners':
  * the designer's PDFs (one single-page PDF per organiser, <CODE>.pdf, titled with its own code) and a list of the organisers with the names printed on them come in;
  * the list must be exactly the organisers of the record (none missing, none unknown, none held back), and each entry must match its record in everything but the
    NAME: where the certificate shows a fuller name than the record, the record is corrected to it in the same step;
  * exactly the pages and PDFs of the organisers are added (never another file changes), the real record is backed up and gets a flag saying the organisers are
    published (from then on every build of the site includes them), and a run that stops half way is finished by running it again;
  * later the same command applies a correction: only the organisers whose name differs (or whose live files are behind) get new files.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest
from finals_fixtures import ORG_DESIGN, title_for, title_pdf
from test_cert_admin import ORG, pdf, sha, tree, world  # noqa: F401  (world is a fixture)
from test_cert_admin_finals import conf_file, nothing_written, page, state

from l3mon.verify import admin, certificate, store

ORG2, ORG3 = "L3M0N26-ORG-XQ7R2", "L3M0N26-ORG-9Z8Y7"
RECORD = {ORG: "An Organiser", ORG2: "Organiser Two", ORG3: "Organiser Three"}
PRINTED = {ORG: "An Organiser Of The Finals", ORG2: "Organiser Two", ORG3: "Organiser Three Full Name"}      # the names on the designer's certificates
REF = {ORG: "org:1", ORG2: "org:2", ORG3: "org:3"}


def org_pdf(code: str, label: str = "first", **kw) -> bytes:
    return title_pdf(code, label, title=title_for(code, "Certificate of Recognition"), **kw)


def row(code: str, name: str, **changes) -> dict:
    return {"verify_code": code, "category": "ORG", "issue_date": "2026-12-12", "source_ref": REF.get(code, "org:9"), "name": name, **changes}


@pytest.fixture
def orgs(world, tmp_path):  # noqa: F811
    conn = store.connect(world.master)
    for code in (ORG2, ORG3):
        store.insert(conn, store.Credential(verify_code=code, category="ORG", issue_date="2026-12-12", source_ref=REF[code], name=RECORD[code]))
    conn.close()
    template = world.private / "org-template.svg"
    template.write_text(ORG_DESIGN, encoding="utf-8")
    world.cfg["TEMPLATE_ORG"] = str(template)
    rows_file = tmp_path / "org-rows.json"
    rows_file.write_text(json.dumps([row(c, PRINTED[c]) for c in (ORG, ORG2, ORG3)]), encoding="utf-8")
    pdfs = tmp_path / "org-pdfs"
    pdfs.mkdir()
    for c in (ORG, ORG2, ORG3):
        (pdfs / f"{c}.pdf").write_bytes(org_pdf(c))
    return SimpleNamespace(w=world, cfg=world.cfg, live=world.live, master=world.master, rows_file=rows_file, pdfs=pdfs, tmp=tmp_path, codes=[ORG, ORG2, ORG3], template=template)


def do_publish(f, **kw):
    return admin.publish_organisers(f.cfg, f.rows_file, f.pdfs, assume_yes=True, who="superior", **kw)


@pytest.fixture
def published(orgs):
    do_publish(orgs)
    return orgs


def write_rows(f, rows, name="org-rows.json") -> Path:
    p = f.tmp / name
    p.write_text(json.dumps(rows), encoding="utf-8")
    return p


def record_row(f, code) -> dict:
    c = sqlite3.connect(f.master)
    try:
        cur = c.execute("select * from credentials where verify_code = ?", (code,))
        return dict(zip([d[0] for d in cur.description], cur.fetchone()))
    finally:
        c.close()


def flag(f):
    c = sqlite3.connect(f.master)
    try:
        r = c.execute("select value from meta where key = 'organisers_published'").fetchone()
        return r[0] if r else None
    finally:
        c.close()


# ------------------------------------------------------------------ the design the server is given

ROOT = Path(__file__).resolve().parents[2]
SHIPPED_DESIGN = ROOT / "tools" / "ops" / "cert-admin-org-design.svg"


def test_the_organisers_design_shipped_with_the_tools_is_a_design_the_server_can_use():
    """tools/ops/cert-admin-update.sh --template-org installs this very file: it must load as a certificate design (it once did not: a comment held a double hyphen,
    which XML does not allow), and it must stay what the server only uses as an identity: no real name, no code, nothing to print."""
    t = certificate.load(SHIPPED_DESIGN)
    assert t.digest and "{{NAME}}" in SHIPPED_DESIGN.read_text(encoding="utf-8")
    text = SHIPPED_DESIGN.read_text(encoding="utf-8")
    assert "L3M0N26-" not in text and "\r" not in text


def test_the_server_accepts_the_shipped_design_for_the_organisers(orgs):
    orgs.template.write_bytes(SHIPPED_DESIGN.read_bytes())
    r = do_publish(orgs, dry_run=True)
    assert r.applied is False and "PUBLISH 3 organiser" in r.plan


# ------------------------------------------------------------------ before: a record and nothing else

def test_the_organisers_design_has_a_setting_and_a_default(tmp_path):
    cfg = admin.load_config(tmp_path / "missing.conf")
    assert cfg["TEMPLATE_ORG"] == "/etc/l3mon/verify/private/org-template.svg"


def test_before_they_are_published_the_organisers_are_only_in_the_record(orgs):
    assert not [p for p in (orgs.live / "c").glob("L3M0N26-ORG-*")] and flag(orgs) is None
    assert "organisers: not published" in admin.status(orgs.cfg)
    assert "OK" in admin.selftest(orgs.cfg)


# ------------------------------------------------------------------ publishing

def test_a_look_at_the_publication_changes_nothing_and_says_which_names_change(orgs):
    before = state(orgs)
    r = do_publish(orgs, dry_run=True)
    assert r.applied is False and "PUBLISH 3 organiser" in r.plan
    assert "An Organiser" in r.plan and "An Organiser Of The Finals" in r.plan and "Organiser Three Full Name" in r.plan
    assert "2 of the 3 names" in r.plan                                               # Organiser Two is the same on the certificate and in the record
    assert state(orgs) == before and nothing_written(orgs)


def test_publishing_adds_exactly_the_pages_and_pdfs_of_the_organisers_and_no_other_file_changes(orgs):
    before = tree(orgs.live)
    r = do_publish(orgs)
    after = tree(orgs.live)
    new = {f"c/{c}.html" for c in orgs.codes} | {f"c/{c}.pdf" for c in orgs.codes}
    assert set(after) - set(before) == new and not set(before) - set(after)
    assert {k for k in before if after[k] != before[k]} == {"build.json"}              # every file that was there is byte for byte what it was
    assert set(r.changed) == new | {"build.json"}
    for c in orgs.codes:
        assert (orgs.pdfs / f"{c}.pdf").read_bytes() == (orgs.live / "c" / f"{c}.pdf").read_bytes()    # the designer's file, untouched
    files = json.loads((orgs.live / "build.json").read_text(encoding="utf-8"))
    assert set(orgs.codes) <= set(files["certificates"]) and all(after[k] == v for k, v in files["files"].items() if k != "build.json")


def test_every_page_shows_the_name_on_the_certificate_the_role_and_the_date_and_links_its_pdf(orgs):
    do_publish(orgs)
    for c in orgs.codes:
        p = page(orgs, c)
        for text in (PRINTED[c], "Organizer", "12 December 2026", f"/{c}/certificate.pdf", "Certificate of Recognition"):
            assert text in p, (c, text)
    assert "An Organiser Of The Finals" in page(orgs, ORG) and ">An Organiser<" not in page(orgs, ORG)


def test_the_record_gets_the_certificates_names_and_nothing_else_of_it_changes(orgs):
    was = {c: record_row(orgs, c) for c in orgs.codes}
    do_publish(orgs)
    for c in orgs.codes:
        now = record_row(orgs, c)
        assert now["name"] == PRINTED[c]
        assert {k: v for k, v in now.items() if k != "name"} == {k: v for k, v in was[c].items() if k != "name"}      # the code, the date, the source: as they were
    assert flag(orgs) == "1"


def test_the_participants_and_the_rest_of_the_record_are_not_touched(orgs):
    c = sqlite3.connect(orgs.master)
    before = c.execute("select * from credentials where category <> 'ORG' order by id").fetchall()
    c.close()
    do_publish(orgs)
    c = sqlite3.connect(orgs.master)
    assert c.execute("select * from credentials where category <> 'ORG' order by id").fetchall() == before
    c.close()


def test_after_publishing_the_server_still_reproduces_the_live_site_and_says_so(published):
    assert "OK" in admin.selftest(published.cfg)
    assert "organisers: published" in admin.status(published.cfg)


def test_a_publication_is_backed_up_and_logged_for_every_organiser(orgs):
    do_publish(orgs)
    backups = sorted(Path(orgs.cfg["BACKUPS"]).glob("*.sqlite"))
    assert len(backups) == 1 and "publish-organisers" in backups[0].name
    c = sqlite3.connect(backups[0])
    assert c.execute("select name from credentials where verify_code = ?", (ORG,)).fetchone()[0] == RECORD[ORG]       # the record as it was
    assert c.execute("select count(*) from meta where key = 'organisers_published'").fetchone()[0] == 0
    c.close()
    lines = Path(orgs.cfg["LOG"]).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and all("publish-organisers" in ln and "superior" in ln for ln in lines)
    assert any(ORG in ln and RECORD[ORG] in ln and PRINTED[ORG] in ln for ln in lines)


def test_the_same_publication_run_again_has_nothing_to_do(published):
    before = state(published)
    with pytest.raises(admin.AdminError, match="nothing"):
        do_publish(published)
    assert state(published) == before


def test_without_yes_it_asks_and_a_no_changes_nothing(orgs, monkeypatch):
    before = state(orgs)
    monkeypatch.setattr("builtins.input", lambda prompt="": "no")
    r = admin.publish_organisers(orgs.cfg, orgs.rows_file, orgs.pdfs)
    assert r.applied is False and state(orgs) == before and nothing_written(orgs)


# ------------------------------------------------------------------ a later correction through the same command

def corrected(f, code, name, name_file="org-rows-2.json"):
    rows = [row(c, name if c == code else PRINTED[c]) for c in f.codes]
    path = write_rows(f, rows, name_file)
    folder = f.tmp / "org-pdfs-2"
    folder.mkdir(exist_ok=True)
    for c in f.codes:
        (folder / f"{c}.pdf").write_bytes((f.live / "c" / f"{c}.pdf").read_bytes())          # the folder as it was left: identical to what is live
    (folder / f"{code}.pdf").write_bytes(org_pdf(code, "corrected"))
    return path, folder


def test_a_later_correction_of_one_name_changes_only_that_organisers_page_and_pdf(published):
    before = tree(published.live)
    path, folder = corrected(published, ORG2, "Organiser Two, Corrected")
    r = admin.publish_organisers(published.cfg, path, folder, assume_yes=True)
    after = tree(published.live)
    assert {k for k in after if after[k] != before.get(k)} == {f"c/{ORG2}.html", f"c/{ORG2}.pdf", "build.json"} and set(r.codes) == {ORG2}
    assert "Organiser Two, Corrected" in page(published, ORG2) and record_row(published, ORG2)["name"] == "Organiser Two, Corrected"
    assert (published.live / "c" / f"{ORG2}.pdf").read_bytes() == org_pdf(ORG2, "corrected")
    assert "OK" in admin.selftest(published.cfg)


def test_a_correction_with_a_pdf_of_an_organiser_whose_name_did_not_change_is_refused(published):
    path, folder = corrected(published, ORG2, "Organiser Two, Corrected")
    (folder / f"{ORG3}.pdf").write_bytes(org_pdf(ORG3, "something else"))
    before = state(published)
    with pytest.raises(admin.AdminError, match="does not change"):
        admin.publish_organisers(published.cfg, path, folder, assume_yes=True)
    assert state(published) == before


@pytest.mark.parametrize("stop_at", range(1, 8))
def test_a_publication_that_stopped_while_swapping_the_files_is_finished_by_running_the_same_command_again(orgs, monkeypatch, stop_at):
    """3 pages, 3 PDFs and build.json are swapped in (7 steps, build.json last). The record already holds the flag and the names when the disk fails."""
    real, calls = os.replace, {"n": 0}

    def flaky(src, dst, *a, **k):
        calls["n"] += 1
        if calls["n"] == stop_at:
            raise OSError("the disk went away")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(admin.AdminError, match="HALF UPDATED"):
        do_publish(orgs)
    monkeypatch.undo()
    assert flag(orgs) == "1"
    look = do_publish(orgs, dry_run=True)
    assert look.applied is False and "only the live files are made to match" in look.plan
    do_publish(orgs)
    after = tree(orgs.live)
    for c in orgs.codes:
        assert PRINTED[c] in page(orgs, c) and after[f"c/{c}.pdf"] == sha(orgs.pdfs / f"{c}.pdf")
    files = json.loads((orgs.live / "build.json").read_text(encoding="utf-8"))
    assert all(after[k] == v for k, v in files["files"].items() if k != "build.json") and set(orgs.codes) <= set(files["certificates"])
    assert "OK" in admin.selftest(orgs.cfg)
    assert [p.name for p in Path(orgs.cfg["WORK"]).iterdir()] == []
    with pytest.raises(admin.AdminError, match="nothing"):
        do_publish(orgs)


# ------------------------------------------------------------------ what is refused, before a single file or record is written

def rows_of(f):
    return json.loads(f.rows_file.read_text(encoding="utf-8"))


def put_rows(f, rows):
    f.rows_file.write_text(json.dumps(rows), encoding="utf-8")


def drop_design(f):
    f.template.unlink()


def hold(code):
    def run(f):
        f.cfg["HELD_BACK"] = f"{f.cfg['HELD_BACK']} {code}".strip()
    return run


# each refusal: what is wrong, and a piece of the message that says so. The message is asserted so that a refusal cannot pass because ANOTHER check happened to stop
# the same input (a left-out organiser also leaves a stray PDF, a held-back one fails the build comparison later): every check must be the one that speaks.
REFUSALS = {
    "a missing pdf": (lambda f: (f.pdfs / f"{ORG2}.pdf").unlink(), "no PDF in"),
    "a pdf that belongs to no organiser of the list": (lambda f: (f.pdfs / "L3M0N26-ORG-QQQQQ.pdf").write_bytes(org_pdf("L3M0N26-ORG-QQQQQ")), "not the certificate of an organiser"),
    "another organisers pdf": (lambda f: (f.pdfs / f"{ORG}.pdf").write_bytes(org_pdf(ORG2)), "not of"),
    "a pdf that names no certificate": (lambda f: (f.pdfs / f"{ORG}.pdf").write_bytes(pdf("untitled")), "does not say which certificate"),
    "a pdf with a script": (lambda f: (f.pdfs / f"{ORG}.pdf").write_bytes(org_pdf(ORG).replace(b"%%EOF", b"<< /S /JavaScript /JS (x) >>\n%%EOF")), "plain PDF"),
    "a pdf of two pages": (lambda f: (f.pdfs / f"{ORG}.pdf").write_bytes(org_pdf(ORG, pages=2)), "more than one page"),
    "an organiser of the record that the list leaves out": (lambda f: put_rows(f, rows_of(f)[:2]), "leaves out"),
    "an organiser who is left out and has no pdf either": (lambda f: (put_rows(f, rows_of(f)[:2]), (f.pdfs / f"{ORG3}.pdf").unlink()), "leaves out"),
    "a code that is not in the record": (lambda f: put_rows(f, rows_of(f) + [row("L3M0N26-ORG-QQQQQ", "Nobody")]), "not an organiser of the record"),
    "a winner in the list": (lambda f: put_rows(f, rows_of(f) + [{"verify_code": "L3M0N26-ACH-CCCCC", "category": "ACH", "issue_date": "2026-12-12", "source_ref": "finals:1",
                                                                   "username": "A", "studio_name": "S", "studio_rank": 1}]), "is not an organiser"),
    "an organiser listed twice": (lambda f: put_rows(f, rows_of(f) + [rows_of(f)[0]]), "have|twice"),
    "another issue date": (lambda f: put_rows(f, [{**r, "issue_date": "2026-12-13"} if r["verify_code"] == ORG else r for r in rows_of(f)]), "only the name may differ"),
    "another source": (lambda f: put_rows(f, [{**r, "source_ref": "org:77"} if r["verify_code"] == ORG else r for r in rows_of(f)]), "only the name may differ"),
    "a name with braces": (lambda f: put_rows(f, [{**r, "name": "{{CODE}}"} if r["verify_code"] == ORG else r for r in rows_of(f)]), "braces"),
    "a name of 61 characters": (lambda f: put_rows(f, [{**r, "name": "x" * 61} if r["verify_code"] == ORG else r for r in rows_of(f)]), "1 to 60 characters"),
    "a held back organiser in the list": (hold(ORG3), "held-back list"),
    "a server without the organisers design": (drop_design, "no design for ORG"),
}


@pytest.mark.parametrize("kind", list(REFUSALS))
def test_a_publication_that_is_not_right_is_refused_before_anything_is_written(orgs, kind):
    setup, message = REFUSALS[kind]
    setup(orgs)
    before = state(orgs)
    with pytest.raises(admin.AdminError, match=message):
        do_publish(orgs)
    assert state(orgs) == before and nothing_written(orgs) and flag(orgs) is None


def test_a_held_back_organiser_is_neither_asked_for_nor_published(orgs):
    hold(ORG3)(orgs)
    put_rows(orgs, [r for r in rows_of(orgs) if r["verify_code"] != ORG3])
    (orgs.pdfs / f"{ORG3}.pdf").unlink()
    r = do_publish(orgs)
    assert set(r.codes) == {ORG, ORG2} and not (orgs.live / "c" / f"{ORG3}.html").exists()
    assert record_row(orgs, ORG3)["name"] == RECORD[ORG3] and "OK" in admin.selftest(orgs.cfg)


def test_a_withdrawn_organiser_is_not_asked_for_and_his_page_says_the_certificate_was_withdrawn(orgs):
    """As for every other category: a withdrawn code has a page that says so, without any name and without a PDF."""
    c = sqlite3.connect(orgs.master)
    c.execute("update credentials set status = 'withdrawn', withdrawn_reason = 'test' where verify_code = ?", (ORG3,))
    c.commit()
    c.close()
    put_rows(orgs, [r for r in rows_of(orgs) if r["verify_code"] != ORG3])
    (orgs.pdfs / f"{ORG3}.pdf").unlink()
    r = do_publish(orgs)
    assert set(r.codes) == {ORG, ORG2}
    notice = page(orgs, ORG3)
    assert "withdrawn" in notice and RECORD[ORG3] not in notice and not (orgs.live / "c" / f"{ORG3}.pdf").exists()
    assert "OK" in admin.selftest(orgs.cfg)


def test_a_database_that_is_not_up_to_date_is_refused_with_the_way_to_bring_it_up(orgs):
    c = sqlite3.connect(orgs.master)
    c.execute("update meta set value = '2' where key = 'schema'")
    c.commit()
    c.close()
    with pytest.raises(admin.AdminError, match="upgrade-db"):
        do_publish(orgs)


# ------------------------------------------------------------------ the organisers after publication: add, put-pdf, and what stays refused

def new_organiser(f, code="L3M0N26-ORG-7K3M9", name="Latecomer Organiser"):
    rows = [row(code, name, source_ref="org:4")]
    path = write_rows(f, rows, "late.json")
    folder = f.tmp / "late-pdfs"
    folder.mkdir(exist_ok=True)
    (folder / f"{code}.pdf").write_bytes(org_pdf(code))
    return path, folder, code


def test_an_organiser_added_before_publication_is_only_a_record(orgs):
    path, _, code = new_organiser(orgs)
    r = admin.add(orgs.cfg, path, orgs.tmp / "no-such-folder", assume_yes=True, who="superior")      # a record-only add needs no PDF
    assert r.applied and not (orgs.live / "c" / f"{code}.html").exists() and record_row(orgs, code)["name"] == "Latecomer Organiser"


def test_an_organiser_added_after_publication_gets_a_page_and_a_pdf_in_the_same_step(published):
    path, folder, code = new_organiser(published)
    before = tree(published.live)
    admin.add(published.cfg, path, folder, assume_yes=True, who="superior")
    after = tree(published.live)
    assert set(after) - set(before) == {f"c/{code}.html", f"c/{code}.pdf"} and {k for k in before if after[k] != before[k]} == {"build.json"}
    assert "Latecomer Organiser" in page(published, code) and "OK" in admin.selftest(published.cfg)


def test_an_organiser_added_after_publication_needs_the_certificate_pdf(published):
    path, folder, code = new_organiser(published)
    (folder / f"{code}.pdf").unlink()
    before = state(published)
    with pytest.raises(admin.AdminError, match="no PDF"):
        admin.add(published.cfg, path, folder, assume_yes=True)
    assert state(published) == before


def test_the_pdf_of_a_published_organiser_can_be_replaced_alone(published):
    new = published.tmp / "new.pdf"
    new.write_bytes(org_pdf(ORG2, "redrawn"))
    before = tree(published.live)
    admin.put_pdf(published.cfg, ORG2, new, assume_yes=True, who="superior")
    after = tree(published.live)
    assert {k for k in after if after[k] != before.get(k)} == {f"c/{ORG2}.pdf", "build.json"}
    assert (published.live / "c" / f"{ORG2}.pdf").read_bytes() == new.read_bytes()
    assert "OK" in admin.selftest(published.cfg)


def test_the_pdf_of_another_certificate_is_refused_for_an_organiser(published):
    new = published.tmp / "new.pdf"
    new.write_bytes(org_pdf(ORG3))
    before = state(published)
    with pytest.raises(admin.AdminError, match="not of"):
        admin.put_pdf(published.cfg, ORG2, new, assume_yes=True)
    assert state(published) == before


@pytest.mark.parametrize("what", ["rename", "edit"])
def test_a_published_organiser_is_not_renamed_or_edited_with_the_other_commands(published, what):
    new = published.tmp / "new.pdf"
    new.write_bytes(org_pdf(ORG2))
    before = state(published)
    with pytest.raises(admin.AdminError, match="publish-organisers"):
        if what == "rename":
            admin.rename(published.cfg, ORG2, "Someone Else", new, assume_yes=True)
        else:
            admin.edit(published.cfg, ORG2, name="Someone Else", pdf_path=new, assume_yes=True)
    assert state(published) == before


# ------------------------------------------------------------------ the way back: withdrawing a published organiser

def test_a_published_organiser_can_be_withdrawn_and_only_his_page_and_pdf_change(published):
    before = tree(published.live)
    r = admin.withdraw(published.cfg, ORG2, "published by mistake", assume_yes=True, who="superior")
    after = tree(published.live)
    assert r.applied
    assert {k for k in after if after[k] != before.get(k)} == {f"c/{ORG2}.html", "build.json"} and set(before) - set(after) == {f"c/{ORG2}.pdf"}
    notice = page(published, ORG2)
    assert "withdrawn" in notice and PRINTED[ORG2] not in notice and not (published.live / "c" / f"{ORG2}.pdf").exists()
    assert record_row(published, ORG2)["status"] == "withdrawn" and record_row(published, ORG)["status"] == "valid"
    assert "OK" in admin.selftest(published.cfg)


def test_the_plan_of_an_organisers_withdrawal_names_him_and_a_look_changes_nothing(published):
    before = state(published)
    r = admin.withdraw(published.cfg, ORG3, "a reason", dry_run=True)
    assert r.applied is False and PRINTED[ORG3] in r.plan and "studio" not in r.plan
    assert state(published) == before


def test_a_withdrawal_that_stopped_half_way_is_finished_by_running_it_again(published, monkeypatch):
    real = os.replace
    calls = []

    def stop_on_the_second_swap(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("disk went away")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", stop_on_the_second_swap)
    with pytest.raises(admin.AdminError, match="HALF UPDATED"):
        admin.withdraw(published.cfg, ORG2, "mistake", assume_yes=True)
    monkeypatch.setattr(os, "replace", real)
    admin.withdraw(published.cfg, ORG2, "mistake", assume_yes=True)
    assert "withdrawn" in page(published, ORG2) and not (published.live / "c" / f"{ORG2}.pdf").exists() and "OK" in admin.selftest(published.cfg)


def test_a_later_correction_leaves_a_withdrawn_organiser_alone(published):
    admin.withdraw(published.cfg, ORG2, "mistake", assume_yes=True)
    rows = write_rows(published, [row(ORG, PRINTED[ORG]), row(ORG3, "Organiser Three Corrected")], "after-withdrawal.json")
    folder = published.tmp / "fix"
    folder.mkdir()
    (folder / f"{ORG3}.pdf").write_bytes(org_pdf(ORG3, "second"))
    before = tree(published.live)
    admin.publish_organisers(published.cfg, rows, folder, assume_yes=True, who="superior")
    after = tree(published.live)
    assert {k for k in after if after[k] != before.get(k)} == {f"c/{ORG3}.html", f"c/{ORG3}.pdf", "build.json"}
    assert "withdrawn" in page(published, ORG2) and "OK" in admin.selftest(published.cfg)


def test_before_publication_an_organiser_cannot_be_withdrawn_here(orgs):
    before = state(orgs)
    with pytest.raises(admin.AdminError, match="not handled here"):
        admin.withdraw(orgs.cfg, ORG2, "a reason", assume_yes=True)
    assert state(orgs) == before


def test_before_publication_an_organiser_is_still_not_handled_by_the_other_commands(orgs):
    with pytest.raises(admin.AdminError, match="not handled here"):
        admin.put_pdf(orgs.cfg, ORG2, orgs.pdfs / f"{ORG2}.pdf", assume_yes=True)


def test_find_says_whether_an_organiser_is_published_and_how_to_change_one(orgs):
    note = lambda: [r["note"] for r in admin.find(orgs.cfg, ORG2)][0]  # noqa: E731
    assert "not handled here" in note()
    do_publish(orgs)
    assert "publish-organisers" in note()


def test_a_winners_list_that_still_has_an_organisers_old_name_is_refused_with_the_way_out(published):
    """The list the winners were added with may hold the organiser too. His record has the certificate's name now, so a list that still says the old name is no
    longer the record, and `edit-many` says where an organiser's name is changed."""
    old = write_rows(published, [row(ORG, RECORD[ORG])], "old-list.json")
    with pytest.raises(admin.AdminError, match="publish-organisers"):
        admin.edit_many(published.cfg, old, published.tmp, assume_yes=True)


# ------------------------------------------------------------------ the command line

def test_the_command_line_publishes_the_organisers(orgs, capsys):
    conf = conf_file(orgs)
    args = ["--config", conf, "publish-organisers", "--rows", str(orgs.rows_file), "--pdf-dir", str(orgs.pdfs)]
    assert admin.main([*args, "--dry-run"]) == 0
    assert "LOOK ONLY" in capsys.readouterr().out and flag(orgs) is None
    assert admin.main([*args, "--yes"]) == 0
    out = capsys.readouterr().out
    assert "DONE" in out and f"/{ORG}" in out and flag(orgs) == "1"
    assert admin.main([*args, "--yes"]) == 1
    assert "STOP" in capsys.readouterr().err
    assert admin.main(["--config", conf, "status"]) == 0
    assert "organisers: published" in capsys.readouterr().out
