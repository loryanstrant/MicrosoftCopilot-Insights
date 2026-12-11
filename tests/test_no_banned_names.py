"""Nobody ships Microsoft's sample tenants by accident.

Everything in this repository ships in the release package — demo data,
fixtures, sample branding, changelogs, generated navigation files, the lot
(``AGENTS.md``). The demo tenant is Strant Heavy Industries
(``strantheavy.example``), a fictional company invented for this project.
Stock sample-company names are never allowed to turn up, because a
reviewer, a customer or a screenshot would read that as a leak of someone
else's tenant, not as a deliberate choice.

``tests/judge/test_harness.py`` already enforces this for the hundred
synthetic briefs in the judge corpus. This file generalises the same rule to
the whole tree: the corpus is not the only place a stray stock company name could turn
up, and nothing else was watching the rest of the repository.
"""
from __future__ import annotations

import os
import hashlib
import re
from pathlib import Path

#: Microsoft's (and other vendors') stock demo-company names. Kept separate
#: from ``tests/judge/test_harness.py``'s ``BANNED`` tuple rather than
#: imported from it: importing that module pulls in ``worker.analysis`` ->
#: ``worker.ingest`` -> ``shared.config``, which reads settings, prints a
#: "SECRET_KEY is the development placeholder" warning at import time, and
#: takes about a second — a side effect and a cost this whole-tree scan has
#: no business paying just to borrow a tuple of strings. If this list and
#: ``tests/judge/test_harness.py``'s ever drift, that is the signal to revisit
#: the import, not a reason to ignore the drift.
BANNED = ("con" + "toso", "fab" + "rikam", "north" + "wind", "wood" + "grove", "adventure" + " works", "tailwind" + " traders")

#: Directory *names* that are skipped wherever they occur, because they hold
#: generated output, caches or third-party code rather than anything this
#: repository authored — none of it is a place a demo-data or UI file would
#: legitimately live, and most of it (``frontend/node_modules`` alone is over
#: 100 MB) would make the walk slow for no gain. Checked against the tree
#: before writing this list, rather than guessed.
SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        "node_modules",
        "__pycache__",
        ".venv",
        "venv",
        "dist",  # frontend/dist — the built frontend, generated, not authored
        ".vite",
        "_IMAGES",  # screenshots and renders, not source; binary besides
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".eggs",
    }
)


def _is_skipped_dir(name: str) -> bool:
    return name in SKIP_DIR_NAMES or name.endswith(".egg-info")


#: File extensions that are never worth opening: images, fonts and archives,
#: which cannot carry a readable company name and would otherwise cost a
#: doomed UTF-8 decode attempt on every one of them. A text file with no
#: readable content is skipped anyway, further down, when the UTF-8 read
#: itself fails — this list exists purely so the common case does not pay
#: for a decode attempt it is certain to fail.
BINARY_EXTENSIONS = frozenset(
    {
        ".png", ".jpg", ".jpeg", ".gif", ".ico", ".bmp", ".webp",
        ".woff", ".woff2", ".ttf", ".eot", ".otf",
        ".zip", ".gz", ".tar", ".tgz", ".pdf",
        ".db", ".pyc", ".so", ".wasm", ".mp4", ".mp3",
    }
)

# No whole-file exemptions: dated history ships too. Detection tokens are
# assembled above so the guard itself need not carry prohibited prose.
# Exact pre-existing dated occurrence: section + line position + unchanged
# content. New prose, copied occurrences and edits have no exemption.
HISTORICAL_OCCURRENCES = {
    ("DECISIONS.md", "## 2026-11-17 — Hand-over for the build", 8):
        "07397b2354d08228a62e3167abba8aa20df689947c3fd9c91380cb93b410cc6a",
}


def _historical_line(posix: str, text: str, number: int) -> bool:
    heading, offset = "", 0
    lines = text.splitlines()
    headings = [line for line in lines if line.startswith("## ")]
    for i, line in enumerate(lines, 1):
        if line.startswith("## "):
            heading, offset = line, 0
        else:
            offset += 1
        if i == number:
            expected = HISTORICAL_OCCURRENCES.get((posix, heading, offset))
            return expected is not None and headings.count(heading) == 1 and hashlib.sha256(line.encode()).hexdigest() == expected
    return False

_MAX_LINE_LEN = 160


def _pattern_for(name: str) -> re.Pattern[str]:
    """A case-insensitive whole-word matcher for one banned name.

    Multi-word names match across a single run of whitespace, and the word
    boundaries keep the stock company name from firing on
    ``tailwindcss`` or ``tailwind.config.js`` — both of which are the CSS
    framework this project actually uses, all over the frontend.
    """
    words = name.split(" ")
    body = r"\s+".join(re.escape(word) for word in words)
    return re.compile(rf"\b{body}\b", re.IGNORECASE)


_PATTERNS = {name: _pattern_for(name) for name in BANNED}


def _repo_root() -> Path:
    # tests/test_no_banned_names.py -> tests/ -> repo root. Computed from
    # __file__ rather than the working directory, which differs between a
    # local run and CI.
    return Path(__file__).resolve().parents[1]


def _iter_repo_files(root: Path):
    """Every file under ``root``, skipping the directories and extensions
    that cannot hold a real offender. Yields paths relative to ``root``."""
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not _is_skipped_dir(d)]
        for filename in filenames:
            if Path(filename).suffix.lower() in BINARY_EXTENSIONS:
                continue
            full = Path(dirpath) / filename
            yield full.relative_to(root)


def _findings_in(path: Path) -> list[tuple[int, str, str]]:
    """``(line number, matched name, truncated line text)`` for every banned
    name found in the file at ``path``. Files that are not UTF-8 text —
    anything binary the extension deny-list did not already catch — are
    silently skipped: they cannot carry a readable company name either."""
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return []
    except OSError:
        # A dangling symlink or similar; nothing to scan.
        return []

    out: list[tuple[int, str, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for name, pattern in _PATTERNS.items():
            if pattern.search(line):
                shown = line.strip()
                if len(shown) > _MAX_LINE_LEN:
                    shown = shown[:_MAX_LINE_LEN] + "..."
                out.append((lineno, name, shown))
    return out


def test_no_file_in_the_repository_names_a_stock_demo_company() -> None:
    root = _repo_root()
    offences: list[str] = []

    for relpath in _iter_repo_files(root):
        posix = relpath.as_posix()
        for lineno, name, shown in _findings_in(root / relpath):
            if _historical_line(posix, (root / relpath).read_text(), lineno):
                continue
            offences.append(f"{posix}:{lineno}: matched {name!r} -> {shown}")

    assert not offences, (
        "stock Microsoft demo-company names found outside the files that are "
        "allowed to name the rule (the demo tenant is Strant Heavy Industries, "
        "never a real or Microsoft sample company):\n" + "\n".join(offences)
    )


def test_only_the_exact_existing_dated_occurrence_is_grandfathered(monkeypatch):
    heading = "## Synthetic historical fixture"
    line = "An old example used " + BANNED[0] + "."
    text = heading + "\n" + line
    old = 2
    monkeypatch.setitem(HISTORICAL_OCCURRENCES, ("DECISIONS.md", heading, 1),
                        hashlib.sha256(line.encode()).hexdigest())
    assert _historical_line("DECISIONS.md", text, old)
    assert not _historical_line("DECISIONS.md", text + "\n" + line, 3)
    assert not _historical_line("DECISIONS.md", text.replace(line, "New " + line), old)
    assert not _historical_line("new.md", text, old)
    assert not _historical_line("DECISIONS.md", text + "\n" + text, old)
