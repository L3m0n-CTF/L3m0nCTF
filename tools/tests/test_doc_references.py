"""The documentation is part of the release: every pointer to a page of it must lead to a page that exists.

A release repository is read by people who never saw how it was built. A comment that says "see docs/x.md" when
there is no such page, or a link in a page that goes nowhere, is a small lie that costs a reader minutes at the
worst moment. These tests keep the pointers honest: they read every tracked text file, find each `docs/...` path
and each relative Markdown link, and fail on the ones that lead nowhere.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# docs/<path>.md or .png, as written in comments, code and pages. A path that ends in a placeholder is not a pointer.
DOC_PATH = re.compile(r"(?<![A-Za-z0-9_./-])docs/[A-Za-z0-9_][A-Za-z0-9_./-]*?\.(?:md|png)(?![A-Za-z0-9_])")
# [text](target): the target of an inline Markdown link.
MD_LINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\s]+)\)")

# Files that write a made-up documentation path on purpose: the hygiene tests build a throwaway tree with one page in it.
NOT_POINTERS = {"tools/tests/test_hygiene.py"}

TEXT_SUFFIXES = {
    ".md", ".py", ".sh", ".yml", ".yaml", ".toml", ".txt", ".conf", ".template", ".html", ".js", ".mjs", ".json",
    ".cnf", ".env", ".example", ".css", ".jinja", ".cfg", ".ini", "",
}


def tracked_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return [ROOT / name for name in out.decode("utf-8").split("\0") if name]


def read(path: Path) -> str | None:
    if path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def test_every_docs_path_in_the_repository_exists():
    missing: dict[str, list[str]] = {}
    for path in tracked_files():
        text = read(path)
        if text is None or path.relative_to(ROOT).as_posix() in NOT_POINTERS:
            continue
        for ref in sorted(set(DOC_PATH.findall(text))):
            if not (ROOT / ref).is_file():
                missing.setdefault(ref, []).append(path.relative_to(ROOT).as_posix())
    report = [f"{ref}  <-  {', '.join(sorted(where)[:4])}{' ...' if len(where) > 4 else ''}" for ref, where in sorted(missing.items())]
    assert not report, "pointers to documentation pages that do not exist:\n  " + "\n  ".join(report)


def test_every_relative_link_in_a_markdown_page_leads_somewhere():
    broken: list[str] = []
    for path in tracked_files():
        if path.suffix.lower() != ".md":
            continue
        text = read(path)
        if text is None:
            continue
        for target in MD_LINK.findall(text):
            if re.match(r"^(?:[a-z][a-z0-9+.-]*:|#|/)", target, re.I):  # a web address, mail address, anchor or site path
                continue
            file_part = target.split("#", 1)[0].split("?", 1)[0]
            if file_part and not (path.parent / file_part).resolve().exists():
                broken.append(f"{path.relative_to(ROOT).as_posix()}: ({target})")
    assert not broken, "links that lead nowhere:\n  " + "\n  ".join(broken)
