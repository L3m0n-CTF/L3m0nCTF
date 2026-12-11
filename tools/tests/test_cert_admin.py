"""cert-admin: how the organisers correct a PUBLISHED participant certificate over SSH, without the owner's laptop (tools/l3mon/verify/admin.py,
docs/runbooks/22-verify-portal.md "Correcting a certificate on the platform").

The PDF is made by the person on his own computer; the command only (1) changes the record in the private credentials database that lives on the
platform VM, (2) builds the page and takes the PDF he handed in, (3) checks that nothing else on the live site would change, and (4) puts the changed
files in place one by one. No browser runs on the server: `printer` hands the given PDF to the build instead of printing one.

What must hold: a look changes nothing; an apply changes exactly the code's page, its PDF and build.json (never any other file); a bad PDF, an
organiser or held-back code, a withdrawn code or a second operator at the same time are refused BEFORE anything is written; a build that fails after
the record was changed puts the record back; every change is logged with who and what.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from l3mon.verify import admin, certificate, site, store

BASE = "https://verify.example.test"
DESIGN = """<svg xmlns="http://www.w3.org/2000/svg" width="297mm" height="210mm" viewBox="0 0 1123 794">
<text id="holder" x="400" y="300" font-size="40">{{USERNAME}}</text>
<text x="561" y="360" font-size="20">{{STUDIO}}</text>
<text x="60" y="760" font-size="14">{{CODE}} · {{DATE}}</text>
<rect id="qr" x="900" y="600" width="120" height="120"/>
</svg>
"""
PAR = [("L3M0N26-PAR-BCDFG", "neo.sample", "Byte Bandits", "prelims:user:1"),
       ("L3M0N26-PAR-HJKLM", "trinity", "Byte Bandits", "prelims:user:2"),
       ("L3M0N26-PAR-NPQRS", "morpheus", "Red Pills", "prelims:user:3")]
HELD = "L3M0N26-PAR-TVWXZ"
ORG = "L3M0N26-ORG-ABCDE"


def pdf(label: str, pages: int = 1, extra: bytes = b"") -> bytes:
    objs = b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count %d >>\nendobj\n" % pages
    for n in range(pages):
        objs += b"%d 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj\n" % (3 + n)
    return b"%PDF-1.4\n" + objs + extra + b"% " + label.encode() + b"\n%%EOF\n"


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(Path(root).rglob("*")) if p.is_file()}


@pytest.fixture
def world(tmp_path):
    """A private folder with the master (three participants, one held back, one organiser), the design, and the live site built from it."""
    private, live, work = tmp_path / "private", tmp_path / "site", tmp_path / "work"
    for d in (private, live.parent, work):
        d.mkdir(parents=True, exist_ok=True)
    master = private / "credentials.sqlite"
    conn = store.connect(master, create=True)
    for code, user, studio, ref in PAR:
        store.insert(conn, store.Credential(verify_code=code, category="PAR", issue_date="2026-11-28", source_ref=ref, username=user, studio_name=studio))
    store.insert(conn, store.Credential(verify_code=HELD, category="PAR", issue_date="2026-11-28", source_ref="prelims:user:9", username="held.back", studio_name="Quiet"))
    store.insert(conn, store.Credential(verify_code=ORG, category="ORG", issue_date="2026-12-12", source_ref="org:1", name="An Organiser"))
    conn.commit()
    conn.close()
    template = private / "par-template.svg"
    template.write_text(DESIGN, encoding="utf-8")
    sponsors = private / "sponsors"
    sponsors.mkdir()
    (sponsors / "sponsors.json").write_text("[]", encoding="utf-8")
    # the live site, as the laptop built it: no organiser page, no held-back page, every PDF printed (here: a stand-in)
    pub = tmp_path / "publishable.sqlite"
    shutil.copy2(master, pub)
    c = sqlite3.connect(pub)
    c.execute("delete from credentials where category = 'ORG' or verify_code = ?", (HELD,))
    c.commit()
    c.close()
    site.build(pub, live, sponsors_dir=sponsors, base_url=BASE, certificates={"PAR": certificate.load(template)},
               printer=lambda code, html, iso: pdf(f"original {code}"))
    cfg = {"MASTER": str(master), "LIVE": str(live), "TEMPLATE": str(template), "SPONSORS": str(sponsors), "WORK": str(work),
           "LOG": str(private / "cert-admin.log"), "BACKUPS": str(private / "backups"), "HELD_BACK": HELD, "BASE_URL": BASE}
    return SimpleNamespace(cfg=cfg, master=master, live=live, private=private, work=work, tmp=tmp_path, template=template)


def new_pdf(w, label="corrected", **kw) -> Path:
    p = w.tmp / "uploaded.pdf"
    p.write_bytes(pdf(label, **kw))
    return p


def username(w, code):
    c = sqlite3.connect(w.master)
    try:
        return c.execute("select username from credentials where verify_code = ?", (code,)).fetchone()[0]
    finally:
        c.close()


# ------------------------------------------------------------------ the two small hooks the command relies on

def test_render_hands_the_job_to_a_printer_when_one_is_given_and_never_looks_for_a_browser(monkeypatch):
    monkeypatch.setenv("L3MON_CHROME", "/definitely/not/a/browser")
    calls = []

    def printer(code, html, iso):
        calls.append((code, html, iso))
        return b"%PDF-1.4 made by the printer"

    out = certificate.render({"L3M0N26-PAR-BCDFG": ("<html>", "2026-11-28")}, printer=printer)
    assert out == {"L3M0N26-PAR-BCDFG": b"%PDF-1.4 made by the printer"}
    assert calls == [("L3M0N26-PAR-BCDFG", "<html>", "2026-11-28")]


def test_a_site_build_can_take_its_pdfs_from_a_printer(world):
    out = world.tmp / "again"
    site.build(world.master, out, sponsors_dir=Path(world.cfg["SPONSORS"]), base_url=BASE, certificates={"PAR": certificate.load(world.template)},
               printer=lambda code, html, iso: pdf(f"made for {code}"))
    assert (out / "c" / "L3M0N26-PAR-BCDFG.pdf").read_bytes() == pdf("made for L3M0N26-PAR-BCDFG")
    assert "/L3M0N26-PAR-BCDFG/certificate.pdf" in (out / "c" / "L3M0N26-PAR-BCDFG.html").read_text(encoding="utf-8")


def test_a_rebuild_carries_the_unchanged_pdfs_over_without_loading_them_into_memory(world, monkeypatch):
    # 1,249 certificates are 870 MB: holding them all made one correction use 930 MB on a server with 1.5 GB free and no swap
    out = world.tmp / "again2"
    shutil.copytree(world.live, out)
    before = tree(out)
    loaded = []
    real = Path.read_bytes

    def tracking(self):
        if self.suffix == ".pdf":
            loaded.append(self.name)
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", tracking)
    site.build(world.tmp / "publishable.sqlite", out, sponsors_dir=Path(world.cfg["SPONSORS"]), base_url=BASE, certificates={"PAR": certificate.load(world.template)},
               printer=lambda code, html, iso: pytest.fail("nothing should be printed"))
    monkeypatch.undo()
    assert loaded == []                                                     # no PDF was read whole
    after = tree(out)
    assert {k: v for k, v in after.items() if k.endswith(".pdf")} == {k: v for k, v in before.items() if k.endswith(".pdf")}   # and every one is still there, byte for byte
    summary = json.loads((out / "build.json").read_text(encoding="utf-8"))
    assert all(after[k] == v for k, v in summary["files"].items() if k.endswith(".pdf"))                                        # build.json still tells the truth


# ------------------------------------------------------------------ rename

def test_a_look_changes_nothing(world):
    before = (tree(world.live), sha(world.master))
    r = admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), dry_run=True)
    assert "Thomas Anderson" in r.plan and "neo.sample" in r.plan
    assert (tree(world.live), sha(world.master)) == before
    assert not Path(world.cfg["LOG"]).exists() and not Path(world.cfg["BACKUPS"]).exists()


def test_a_rename_changes_the_record_the_page_and_the_pdf_and_nothing_else(world):
    before = tree(world.live)
    other_pages = {k: v for k, v in before.items() if k not in ("c/L3M0N26-PAR-BCDFG.html", "c/L3M0N26-PAR-BCDFG.pdf", "build.json")}
    up = new_pdf(world, "the corrected certificate")
    admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", up, assume_yes=True, who="superior")
    after = tree(world.live)
    assert {k for k in after if after[k] != before.get(k)} == {"c/L3M0N26-PAR-BCDFG.html", "c/L3M0N26-PAR-BCDFG.pdf", "build.json"}
    assert set(after) == set(before) and {k: after[k] for k in other_pages} == other_pages          # every other file is byte for byte what it was
    assert (world.live / "c" / "L3M0N26-PAR-BCDFG.pdf").read_bytes() == up.read_bytes()            # his file, exactly
    page = (world.live / "c" / "L3M0N26-PAR-BCDFG.html").read_text(encoding="utf-8")
    assert "Thomas Anderson" in page and "neo.sample" not in page
    assert username(world, "L3M0N26-PAR-BCDFG") == "Thomas Anderson"
    # the live build.json describes what is now live, so a later laptop build or publish is not confused
    files = json.loads((world.live / "build.json").read_text(encoding="utf-8"))["files"]
    assert all(after[k] == v for k, v in files.items() if k != "build.json")


def test_a_rename_is_backed_up_and_logged_with_who_what_and_the_pdf_fingerprint(world):
    up = new_pdf(world)
    admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", up, assume_yes=True, who="superior")
    backups = list(Path(world.cfg["BACKUPS"]).glob("credentials-*.sqlite"))
    assert len(backups) == 1
    old = sqlite3.connect(backups[0])
    assert old.execute("select username from credentials where verify_code = 'L3M0N26-PAR-BCDFG'").fetchone()[0] == "neo.sample"   # the state before
    old.close()
    line = Path(world.cfg["LOG"]).read_text(encoding="utf-8").strip().splitlines()[-1]
    assert "superior" in line and "rename" in line and "L3M0N26-PAR-BCDFG" in line and "neo.sample" in line and "Thomas Anderson" in line and sha(up) in line


def test_only_a_valid_participant_code_that_is_published_can_be_renamed(world):
    up = new_pdf(world)
    before = (tree(world.live), sha(world.master))
    for code, why in ((ORG, "organiser"), (HELD, "held back"), ("L3M0N26-PAR-BBBBB", "no such code"), ("not-a-code", "not a code")):
        with pytest.raises(admin.AdminError):
            admin.rename(world.cfg, code, "X Y", up, assume_yes=True)
        # refused BEFORE anything is written: the record, the live site, the backups and the log are as they were
        assert (tree(world.live), sha(world.master)) == before, why
        assert not Path(world.cfg["BACKUPS"]).exists() and not Path(world.cfg["LOG"]).exists(), why
    admin.withdraw(world.cfg, "L3M0N26-PAR-HJKLM", "test", assume_yes=True)
    with pytest.raises(admin.AdminError, match="valid"):
        admin.rename(world.cfg, "L3M0N26-PAR-HJKLM", "X Y", up, assume_yes=True)


@pytest.mark.parametrize("name", ["", "   ", "x" * 61, "Bad {{CODE}}", "tab\there", "new\nline"])
def test_a_name_that_could_not_be_printed_safely_is_refused_before_anything_is_written(world, name):
    before = (tree(world.live), sha(world.master))
    with pytest.raises(admin.AdminError):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", name, new_pdf(world), assume_yes=True)
    assert (tree(world.live), sha(world.master)) == before


BAD_PDFS = {
    "not-a-pdf": lambda: b"not a pdf at all",
    "no-end-mark": lambda: pdf("x")[:-8],
    "two-pages": lambda: pdf("x", pages=2),
    "javascript": lambda: pdf("x", extra=b"<< /S /JavaScript /JS (app.alert(1)) >>\n"),
    "launch-action": lambda: pdf("x", extra=b"<< /S /Launch >>\n"),
    "encrypted": lambda: pdf("x", extra=b"/Encrypt 9 0 R\n"),
    "too-large": lambda: pdf("x") + b"0" * (5 * 1024 * 1024),
    "empty": lambda: b"",
}


@pytest.mark.parametrize("kind", list(BAD_PDFS))
def test_a_pdf_that_is_not_a_plain_one_page_certificate_is_refused_before_anything_is_written(world, kind):
    p = world.tmp / "bad.pdf"
    p.write_bytes(BAD_PDFS[kind]())
    before = (tree(world.live), sha(world.master))
    with pytest.raises(admin.AdminError):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", p, assume_yes=True)
    assert (tree(world.live), sha(world.master)) == before and not Path(world.cfg["BACKUPS"]).exists()


SCANNER_WORDS = [b"/JS ", b"/JS\x00", b"/JavaScript", b"/Launch", b"/EmbeddedFile", b"/SubmitForm", b"/ImportData", b"/GoToR", b"/Encrypt", b"/RichMedia", b"/XFA", b"/Type /Page "]


def stream_with(body: bytes) -> bytes:
    return b"10 0 obj\n<< /Length %d >>\nstream\n" % len(body) + body + b"\nendstream\nendobj\n"


@pytest.mark.parametrize("word", SCANNER_WORDS)
def test_binary_stream_data_that_happens_to_hold_a_scanner_word_is_not_a_script(word):
    """A font or an image is compressed binary: three of its random bytes can spell `/JS` (it happened with a Canva certificate: an embedded font). The safety scan reads
    the PDF's syntax, not the data inside its streams."""
    data = pdf("x", extra=stream_with(b"\x0bP[Q8\x01\xd5'y" + word + b"\xd8\xfc[\xd8~a\xe0"))
    assert admin.read_pdf(_write(data)) == data


@pytest.mark.parametrize("where", ["before", "after"])
@pytest.mark.parametrize("word", [b"<< /S /JavaScript /JS (x) >>\n", b"<< /S /Launch >>\n", b"/Encrypt 9 0 R\n"])
def test_a_script_in_the_syntax_is_still_refused_next_to_a_stream(word, where):
    extra = word + stream_with(b"\x00\x01") if where == "before" else stream_with(b"\x00\x01") + word
    with pytest.raises(admin.AdminError, match="plain PDF"):
        admin.read_pdf(_write(pdf("x", extra=extra)))


def test_a_script_in_a_streams_own_dictionary_is_still_refused():
    data = pdf("x", extra=b"10 0 obj\n<< /Length 2 /JS (app.alert(1)) >>\nstream\nab\nendstream\nendobj\n")
    with pytest.raises(admin.AdminError, match="plain PDF"):
        admin.read_pdf(_write(data))


def test_a_second_page_is_still_counted_when_a_stream_sits_between_the_pages():
    extra = stream_with(b"\x00\x01") + b"11 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj\n"
    with pytest.raises(admin.AdminError, match="more than one page"):
        admin.read_pdf(_write(pdf("x", extra=extra)))


def _write(data: bytes) -> Path:
    import tempfile
    f = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    f.write(data)
    f.close()
    return Path(f.name)


def test_a_missing_pdf_file_is_refused(world):
    with pytest.raises(admin.AdminError, match="no such file"):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", world.tmp / "nope.pdf", assume_yes=True)


def test_without_yes_the_command_asks_and_a_no_changes_nothing(world, monkeypatch):
    before = (tree(world.live), sha(world.master))
    monkeypatch.setattr("builtins.input", lambda prompt="": "no")
    r = admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world))
    assert r.applied is False and (tree(world.live), sha(world.master)) == before


def test_without_yes_and_without_a_person_to_ask_it_refuses(world, monkeypatch):
    def no_tty(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_tty)
    with pytest.raises(admin.AdminError, match="--yes"):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world))


def test_a_design_that_is_not_the_one_the_live_site_was_built_with_is_stopped_before_it_could_touch_other_certificates(world):
    # if the server's copy of the design differed, every certificate would count as changed and be reprinted with the one uploaded PDF
    world.template.write_text(DESIGN.replace("font-size=\"40\"", "font-size=\"41\""), encoding="utf-8")
    before = (tree(world.live), sha(world.master))
    with pytest.raises(admin.AdminError):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    assert tree(world.live) == before[0]
    assert sha(world.master) == before[1] or username(world, "L3M0N26-PAR-BCDFG") == "neo.sample"   # the record is back as it was
    assert username(world, "L3M0N26-PAR-BCDFG") == "neo.sample"


def test_a_server_whose_sponsors_differ_from_the_live_site_is_stopped_because_the_page_would_need_files_the_live_site_lacks(world):
    # a new sponsor logo is a new asset that the corrected page would point to and nothing live has: refused, and the record is put back
    sp = Path(world.cfg["SPONSORS"])
    (sp / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100"><rect width="300" height="100" fill="#123"/></svg>', encoding="utf-8")
    (sp / "sponsors.json").write_text('[{"name": "A New Sponsor", "file": "logo.svg"}]', encoding="utf-8")
    before = tree(world.live)
    with pytest.raises(admin.AdminError, match="does not have"):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    assert tree(world.live) == before and username(world, "L3M0N26-PAR-BCDFG") == "neo.sample"


def test_tools_on_the_server_that_draw_every_page_a_little_differently_than_the_ones_that_built_the_live_site_still_change_only_the_three_files(world, monkeypatch):
    # what really happened on 29 Nov: the live pages were built by older tools; the server's tools write the same pages with different markup
    real_page = site.page
    monkeypatch.setattr(site, "page", lambda **kw: real_page(**kw).replace("</body>", "<!-- newer tools --></body>"))
    before = tree(world.live)
    admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    after = tree(world.live)
    assert {k for k in after if after[k] != before.get(k)} == {"c/L3M0N26-PAR-BCDFG.html", "c/L3M0N26-PAR-BCDFG.pdf", "build.json"}
    assert "newer tools" not in (world.live / "c" / "L3M0N26-PAR-HJKLM.html").read_text(encoding="utf-8")      # the others are untouched
    assert "Thomas Anderson" in (world.live / "c" / "L3M0N26-PAR-BCDFG.html").read_text(encoding="utf-8")
    files = json.loads((world.live / "build.json").read_text(encoding="utf-8"))["files"]
    assert all(after[k] == v for k, v in files.items() if k != "build.json")                                   # build.json still tells the truth about the live files


def test_a_change_that_would_also_touch_another_certificate_is_refused_and_the_record_put_back(world):
    # a bug in a command (here: a withdrawal that hits two rows) must be caught by the comparison of the two builds, whatever the command meant to do
    def too_much(conn):
        store.withdraw(conn, "L3M0N26-PAR-HJKLM", "oops")
        store.withdraw(conn, "L3M0N26-PAR-NPQRS", "oops")

    def rows():
        c = sqlite3.connect(world.master)
        try:
            return c.execute("select * from credentials order by id").fetchall()
        finally:
            c.close()

    before = (tree(world.live), rows())
    with pytest.raises(admin.AdminError, match="should not"):
        admin._apply(world.cfg, action="withdraw", code="L3M0N26-PAR-HJKLM", mutate=too_much, pdf=None, expect_changed={"c/L3M0N26-PAR-HJKLM.html"},
                     expect_removed={"c/L3M0N26-PAR-HJKLM.pdf"}, old="x", new="y", who="test", check_page=None)
    assert (tree(world.live), rows()) == before          # the same rows (a restored SQLite file holds the same data, not necessarily the same bytes)


def test_a_build_that_fails_after_the_record_changed_puts_the_record_back_and_publishes_nothing(world):
    Path(world.cfg["SPONSORS"], "sponsors.json").write_text("{this is not json", encoding="utf-8")
    before = tree(world.live)
    with pytest.raises(admin.AdminError):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    assert username(world, "L3M0N26-PAR-BCDFG") == "neo.sample" and tree(world.live) == before


def test_two_operators_at_the_same_time_are_refused(world):
    lock = Path(world.cfg["WORK"]) / ".cert-admin.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("someone else, pid 1", encoding="utf-8")
    before = tree(world.live)
    with pytest.raises(admin.AdminError, match="someone else|running|lock"):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    assert tree(world.live) == before and lock.exists()                  # not ours: left alone


def test_the_lock_is_released_after_a_run_and_after_a_refusal(world):
    admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    assert not (Path(world.cfg["WORK"]) / ".cert-admin.lock").exists()
    with pytest.raises(admin.AdminError):
        admin.rename(world.cfg, ORG, "X Y", new_pdf(world), assume_yes=True)
    assert not (Path(world.cfg["WORK"]) / ".cert-admin.lock").exists()
    admin.rename(world.cfg, "L3M0N26-PAR-HJKLM", "Trinity Moss", new_pdf(world, "second"), assume_yes=True)      # a second run works


def test_nothing_is_left_in_the_work_folder(world):
    admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    assert [p.name for p in Path(world.cfg["WORK"]).iterdir()] == []


def test_a_name_with_other_scripts_and_markup_is_shown_as_text(world):
    admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "<b>Lê Quốc Anh</b> & 제임스", new_pdf(world), assume_yes=True)
    page = (world.live / "c" / "L3M0N26-PAR-BCDFG.html").read_text(encoding="utf-8")
    assert "&lt;b&gt;Lê Quốc Anh&lt;/b&gt; &amp; 제임스" in page and "<b>Lê" not in page


# ------------------------------------------------------------------ put-pdf, withdraw, find

def test_putting_a_new_pdf_for_the_same_name_replaces_only_the_pdf_and_build_json(world):
    before = tree(world.live)
    up = new_pdf(world, "a better layout")
    admin.put_pdf(world.cfg, "L3M0N26-PAR-HJKLM", up, assume_yes=True, who="superior")
    after = tree(world.live)
    assert {k for k in after if after[k] != before.get(k)} == {"c/L3M0N26-PAR-HJKLM.pdf", "build.json"}
    assert (world.live / "c" / "L3M0N26-PAR-HJKLM.pdf").read_bytes() == up.read_bytes()


def test_withdrawing_flips_the_page_removes_the_pdf_and_leaves_everything_else(world):
    before = tree(world.live)
    admin.withdraw(world.cfg, "L3M0N26-PAR-NPQRS", "asked to be removed", assume_yes=True, who="superior")
    after = tree(world.live)
    assert set(before) - set(after) == {"c/L3M0N26-PAR-NPQRS.pdf"} and not (set(after) - set(before))
    assert {k for k in after if after[k] != before.get(k)} == {"c/L3M0N26-PAR-NPQRS.html", "build.json"}
    page = (world.live / "c" / "L3M0N26-PAR-NPQRS.html").read_text(encoding="utf-8")
    assert "withdrawn" in page.lower() and "morpheus" not in page
    c = sqlite3.connect(world.master)
    assert c.execute("select status, withdrawn_reason from credentials where verify_code = 'L3M0N26-PAR-NPQRS'").fetchone() == ("withdrawn", "asked to be removed")
    c.close()


def test_a_withdrawal_needs_a_reason(world):
    with pytest.raises(admin.AdminError, match="reason"):
        admin.withdraw(world.cfg, "L3M0N26-PAR-NPQRS", "  ", assume_yes=True)


def test_find_looks_in_usernames_studios_and_codes_and_shows_no_organiser_or_held_back_code_as_changeable(world):
    rows = admin.find(world.cfg, "bandits")
    assert {r["code"] for r in rows} == {"L3M0N26-PAR-BCDFG", "L3M0N26-PAR-HJKLM"}
    assert [r["code"] for r in admin.find(world.cfg, "NPQRS")] == ["L3M0N26-PAR-NPQRS"]
    assert admin.find(world.cfg, "held.back")[0]["note"] == "held back: not published"
    assert admin.find(world.cfg, "An Organiser")[0]["note"] == "organiser: not handled here"
    assert admin.find(world.cfg, "no such person at all") == []


def test_find_does_not_take_a_long_text_or_an_empty_one(world):
    for text in ("", "  ", "x" * 80):
        with pytest.raises(admin.AdminError):
            admin.find(world.cfg, text)


# ------------------------------------------------------------------ crash safety and re-running

def test_a_failure_before_the_files_are_ready_never_touches_the_real_record_at_all(world):
    # the real database changes only AFTER the new files are built, checked and staged: a crash or a kill before that leaves it byte for byte as it was
    Path(world.cfg["SPONSORS"], "sponsors.json").write_text("{this is not json", encoding="utf-8")
    before = (tree(world.live), sha(world.master))
    with pytest.raises(admin.AdminError):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    assert (tree(world.live), sha(world.master)) == before
    assert not Path(world.cfg["BACKUPS"]).exists() and not Path(world.cfg["LOG"]).exists()


def test_a_rename_that_stopped_while_swapping_the_files_is_finished_by_running_the_same_command_again(world, monkeypatch):
    up = new_pdf(world, "the corrected certificate")
    real, calls = os.replace, {"n": 0}

    def flaky(src, dst, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("the disk went away")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(admin.AdminError, match="HALF UPDATED"):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", up, assume_yes=True)
    assert not [p.name for p in world.live.rglob("*") if ".new-" in p.name]          # the files that were not swapped in are not left lying about
    monkeypatch.undo()
    admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", up, assume_yes=True)           # the same command, again
    after = tree(world.live)
    assert (world.live / "c" / "L3M0N26-PAR-BCDFG.pdf").read_bytes() == up.read_bytes()
    assert "Thomas Anderson" in (world.live / "c" / "L3M0N26-PAR-BCDFG.html").read_text(encoding="utf-8")
    files = json.loads((world.live / "build.json").read_text(encoding="utf-8"))["files"]
    assert all(after[k] == v for k, v in files.items() if k != "build.json")
    assert username(world, "L3M0N26-PAR-BCDFG") == "Thomas Anderson"
    assert [p.name for p in Path(world.cfg["WORK"]).iterdir()] == []


def test_a_withdrawal_that_stopped_while_swapping_the_files_is_finished_by_running_the_same_command_again(world, monkeypatch):
    real, calls = os.replace, {"n": 0}

    def flaky(src, dst, *a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("the disk went away")
        return real(src, dst, *a, **k)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(admin.AdminError, match="HALF UPDATED"):
        admin.withdraw(world.cfg, "L3M0N26-PAR-NPQRS", "asked to be removed", assume_yes=True)
    monkeypatch.undo()
    admin.withdraw(world.cfg, "L3M0N26-PAR-NPQRS", "asked to be removed", assume_yes=True)         # already withdrawn in the record: only the files are finished
    assert not (world.live / "c" / "L3M0N26-PAR-NPQRS.pdf").exists()
    assert "withdrawn" in (world.live / "c" / "L3M0N26-PAR-NPQRS.html").read_text(encoding="utf-8").lower()
    after = tree(world.live)
    files = json.loads((world.live / "build.json").read_text(encoding="utf-8"))["files"]
    assert set(files) - {"build.json"} == set(after) - {"build.json"} and all(after[k] == v for k, v in files.items() if k != "build.json")


def test_withdrawing_a_code_that_is_already_withdrawn_and_already_gone_from_the_site_changes_nothing_more(world):
    admin.withdraw(world.cfg, "L3M0N26-PAR-NPQRS", "asked to be removed", assume_yes=True)
    before = (tree(world.live), sha(world.master))
    admin.withdraw(world.cfg, "L3M0N26-PAR-NPQRS", "asked to be removed", assume_yes=True)
    assert tree(world.live) == before[0] and sha(world.master) == before[1]


@pytest.mark.skipif(os.name != "posix", reason="a dead process can only be recognised on the server's kind of system")
def test_a_lock_left_by_a_process_that_no_longer_exists_does_not_block_anybody(world):
    import socket
    lock = Path(world.cfg["WORK"]) / ".cert-admin.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(f"somebody, pid 2147483, host {socket.gethostname()}, 2026-11-28T00:00:00Z", encoding="utf-8")
    admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    assert username(world, "L3M0N26-PAR-BCDFG") == "Thomas Anderson" and not lock.exists()


@pytest.mark.skipif(os.name != "posix", reason="a live process can only be recognised on the server's kind of system")
def test_a_lock_held_by_a_running_process_is_respected(world):
    import socket
    lock = Path(world.cfg["WORK"]) / ".cert-admin.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text(f"somebody, pid {os.getpid()}, host {socket.gethostname()}, 2026-11-28T00:00:00Z", encoding="utf-8")
    with pytest.raises(admin.AdminError, match="running"):
        admin.rename(world.cfg, "L3M0N26-PAR-BCDFG", "Thomas Anderson", new_pdf(world), assume_yes=True)
    assert lock.exists()


def test_the_process_asks_to_be_the_first_one_the_kernel_stops_when_memory_runs_out(tmp_path):
    f = tmp_path / "oom_score_adj"
    f.write_text("0", encoding="utf-8")
    admin.prefer_to_be_stopped_first(f)
    assert f.read_text(encoding="utf-8").strip() == "1000"
    admin.prefer_to_be_stopped_first(tmp_path / "does-not-exist")          # nothing to write to (not Linux): no error


# ------------------------------------------------------------------ the self-test run once after the set-up

def test_the_selftest_passes_on_a_server_that_matches_the_live_site_and_changes_nothing(world):
    before = (tree(world.live), sha(world.master))
    out = admin.selftest(world.cfg)
    assert "OK" in out
    assert (tree(world.live), sha(world.master)) == before
    assert not Path(world.cfg["BACKUPS"]).exists() and not Path(world.cfg["LOG"]).exists()
    assert [p.name for p in Path(world.cfg["WORK"]).iterdir()] == []


def test_the_selftest_fails_when_the_design_on_the_server_is_not_the_one_the_live_site_was_made_with(world):
    world.template.write_text(DESIGN.replace('font-size="40"', 'font-size="41"'), encoding="utf-8")
    with pytest.raises(admin.AdminError, match="design"):
        admin.selftest(world.cfg)


def test_the_selftest_fails_when_a_page_would_point_to_a_file_the_live_site_lacks(world):
    sp = Path(world.cfg["SPONSORS"])
    (sp / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 100"><rect width="300" height="100" fill="#123"/></svg>', encoding="utf-8")
    (sp / "sponsors.json").write_text('[{"name": "A New Sponsor", "file": "logo.svg"}]', encoding="utf-8")
    with pytest.raises(admin.AdminError, match="does not have"):
        admin.selftest(world.cfg)


def test_the_selftest_refuses_while_a_correction_is_running(world):
    lock = Path(world.cfg["WORK"]) / ".cert-admin.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("someone else, pid 1", encoding="utf-8")
    with pytest.raises(admin.AdminError, match="running"):
        admin.selftest(world.cfg)


# ------------------------------------------------------------------ configuration

def test_the_settings_file_is_read_and_a_missing_file_gives_the_defaults(tmp_path):
    conf = tmp_path / "cert-admin.conf"
    conf.write_text('# a comment\nMASTER=/x/credentials.sqlite\nHELD_BACK="L3M0N26-PAR-AAAAA L3M0N26-PAR-BBBBB"\n\nLIVE = /x/site\n', encoding="utf-8")
    cfg = admin.load_config(conf)
    assert cfg["MASTER"] == "/x/credentials.sqlite" and cfg["LIVE"] == "/x/site" and cfg["HELD_BACK"] == "L3M0N26-PAR-AAAAA L3M0N26-PAR-BBBBB"
    assert admin.load_config(tmp_path / "missing.conf")["MASTER"] == "/etc/l3mon/verify/private/credentials.sqlite"


def test_a_settings_line_with_an_unknown_key_is_refused(tmp_path):
    conf = tmp_path / "cert-admin.conf"
    conf.write_text("MASTERR=/x\n", encoding="utf-8")
    with pytest.raises(admin.AdminError, match="MASTERR"):
        admin.load_config(conf)
