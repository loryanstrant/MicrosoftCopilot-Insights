"""The research behind brief-quality scoring, read for the product to show.

``docs/research/references.json`` is the canonical reference list (decided
2026-11-17, ``DECISIONS.md`` → *The research is shipped, not just filed*, and
``docs/brief-quality.md`` → *References in the product*). This module turns that
file into the shape About → Methodology and the coaching pages render.

**Why it is read from disk rather than imported as a Python literal.** The list
is maintained as research, beside ``brief-quality-research.md``, by whoever last
checked the sources — and it is reviewed as data: a reviewer can see that a URL
moved or a paper was added without reading Python. Copying it into a module
would make two things to keep in step, and the one that drifts would be the one
the product actually shows. One file, one copy, read at the point of use.

**Why it is in the shipped image at all.** ``.dockerignore`` excludes ``docs/``
and ``*.md`` — none of the documentation belongs in a container — so this file
is only there because of the exception line ``!docs/research/references.json``
immediately after them. Remove that line and nothing fails at build or at test
time: the About page just quietly lists no references, in production only.
``tests/test_references.py`` asserts the line is present *and* that it comes
after the ``docs/`` line, because an exception before its exclusion does
nothing.

**A missing or unreadable file degrades, it does not fail.** The About page is
where somebody goes when they are already unsure what the product is doing, so
it is the last page that should return a 500. A failure is logged and the same
shape comes back with nothing in it.

**An unknown ``kind`` is logged loudly and left out, rather than raised.** It is
logged at error level naming the entry, so it cannot pass unnoticed, but it does
not take the page down with it — same reasoning as above, and the kinds are
asserted in the test suite, which is the gate that stops one shipping. An entry
left out is not counted either, so ``count`` never disagrees with what is on
screen.

The returned dictionary is cached and shared: treat it as read-only.
"""
from __future__ import annotations

import json
import logging
import os
import re
from functools import lru_cache

logger = logging.getLogger("shared.references")

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: Resolved from this file, never from the working directory: the API, the
#: worker and the test suite are all started from different places.
REFERENCES_PATH = os.path.join(_PROJECT_ROOT, "docs", "research", "references.json")

#: The three kinds, in the order About → Methodology shows them, each with the
#: heading that goes above it. The order is the product's, not the file's.
GROUPS = (
    ("microsoft", "Microsoft"),
    ("provider", "Model providers"),
    ("paper", "Research papers"),
)

#: The tag the coaching pages ask for. Microsoft's own guidance is tagged first
#: in the file, and file order is preserved, so the first link a person is given
#: points at material their organisation already trusts
#: (``docs/brief-quality.md`` → *References in the product*).
COACHING_TAG = "coaching"

#: "… Checked 17 November 2026." in ``_about`` is when somebody last opened
#: every link. Kept in the prose rather than as its own field because that
#: sentence is what a reader of the raw file sees first.
_CHECKED = re.compile(r"Checked\s+([^.]+)\.")


def _shown(entry: dict) -> dict:
    """The four fields a page renders. ``kind`` and ``tags`` decide placement,
    which is this module's job and not the browser's."""
    return {
        "id": entry.get("id"),
        "publisher": entry.get("publisher"),
        "title": entry.get("title"),
        "url": entry.get("url"),
    }


def _empty() -> dict:
    """The same shape with nothing in it, for when the file cannot be read."""
    return {
        "checked": None,
        "count": 0,
        "groups": [{"key": key, "label": label, "references": []} for key, label in GROUPS],
        "coaching": [],
    }


@lru_cache(maxsize=1)
def load_references() -> dict:
    """The reference list, grouped and ready to serialise.

    Cached for the life of the process: the file ships inside the image, so it
    cannot change under a running container, and re-reading it on every request
    to About would be work with no possible new answer.
    """
    try:
        with open(REFERENCES_PATH, encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, ValueError) as exc:
        logger.warning(
            "Reference list unavailable at %s (%s); About will list none. "
            "Check the '!docs/research/references.json' line in .dockerignore.",
            REFERENCES_PATH,
            exc,
        )
        return _empty()

    entries = raw.get("references") or []
    buckets: dict[str, list[dict]] = {key: [] for key, _ in GROUPS}
    coaching: list[dict] = []
    for entry in entries:
        kind = entry.get("kind")
        if kind not in buckets:
            logger.error(
                "Reference '%s' has kind %r, which is none of %s; leaving it out.",
                entry.get("id"),
                kind,
                ", ".join(key for key, _ in GROUPS),
            )
            continue
        shown = _shown(entry)
        buckets[kind].append(shown)
        if COACHING_TAG in (entry.get("tags") or []):
            coaching.append(shown)

    about = raw.get("_about") or ""
    checked = _CHECKED.search(about)
    return {
        "checked": checked.group(1).strip() if checked else None,
        "count": sum(len(refs) for refs in buckets.values()),
        "groups": [
            {"key": key, "label": label, "references": buckets[key]}
            for key, label in GROUPS
        ],
        "coaching": coaching,
    }
