"""No date on screen is left for the machine to format.

``frontend/src/lib/format.test.ts`` proves the shared helpers render the way we
chose. This proves nobody has quietly gone around them — which is how the
problem arrived in the first place, one new date column at a time.

It reads the frontend source as text rather than running it, because the thing
being checked *is* the source: a call that omits its locale argument. Running
the app could never see the omission, only its result on whatever machine the
test happened to run on, which is the bug.

What it cannot see, said plainly so nobody reads a pass as more than it is: a
bare ``someDate.toLocaleString()`` on a variable, with no options and no
``new Date`` in front of it, is indistinguishable here from the ~150 bare
``count.toLocaleString()`` calls that format numbers. Telling those apart needs
types, not text. Every *named* way of formatting a date — the three
``toLocale*String`` forms with options, and ``Intl.DateTimeFormat`` — is
covered.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "frontend" / "src"
FORMAT_TS = SRC / "lib" / "format.ts"

#: The one locale every date and time is formatted in. Defined once in
#: ``format.ts``; every call site passes it.
LOCALE = "DISPLAY_LOCALE"

#: Option keys that only a date or a time would ask for. A ``toLocaleString``
#: carrying one of these is formatting an instant, not a number.
DATE_OPTIONS = ("weekday:", "year:", "month:", "day:", "hour:", "minute:", "second:", "timeZone:", "...options")

#: Both ways of formatting a date in a browser. ``Intl.DateTimeFormat`` is the
#: other ordinary one and is exactly as locale-sensitive, so a guard that only
#: watched ``toLocaleDateString`` would wave the same bug straight back in.
CALL = re.compile(r"\.toLocale(Date|Time)?String\s*\(|\bIntl\.DateTimeFormat\s*\(")


def _sources() -> list[Path]:
    """Every file that puts something on a screen.

    Test files are skipped: ``format.test.ts`` deliberately asks
    ``new Intl.DateTimeFormat()`` what the machine's own locale is, to check it
    is *not* the one we pin — which is the assertion that makes the rest of
    that file mean anything.
    """
    return sorted(
        p
        for p in SRC.rglob("*")
        if p.suffix in (".ts", ".tsx") and not p.name.endswith((".test.ts", ".test.tsx"))
    )


def _arguments(text: str, open_paren: int) -> str:
    """The text between a call's brackets, brackets inside it included."""
    depth = 0
    for i in range(open_paren, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return text[open_paren + 1 : i]
    raise AssertionError("unbalanced brackets")


def _formats_a_date(kind: str | None, args: str, before: str) -> bool:
    """Whether this call formats an instant rather than a number.

    ``toLocaleDateString`` and ``toLocaleTimeString`` always do. Plain
    ``toLocaleString`` is shared with numbers — around 150 of those format a
    count — so it only counts when the call asks for a date field, or when it
    is called straight off a ``new Date``.
    """
    if kind:
        return True
    return any(opt in args for opt in DATE_OPTIONS) or before.rstrip().endswith(")") and "new Date(" in before[-80:]


def test_every_date_on_screen_is_formatted_in_one_pinned_locale() -> None:
    offenders: list[str] = []
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        for m in CALL.finditer(text):
            args = _arguments(text, m.end() - 1)
            # An Intl.DateTimeFormat is a date by its name; the toLocale* forms
            # need deciding, because one of them is shared with numbers.
            if not m.group(0).startswith("Intl") and not _formats_a_date(
                m.group(1), args, text[: m.start()]
            ):
                continue
            first = args.split(",", 1)[0].strip()
            pinned_zone = any(re.search(rf"\b{pattern}\s*[,}}]", args) for pattern in (r"timeZone: UTC", r"timeZone"))
            if first != LOCALE or path != FORMAT_TS or not pinned_zone:
                line = text[: m.start()].count("\n") + 1
                offenders.append(
                    f"{path.relative_to(SRC.parent.parent)}:{line} passes {first or '(nothing)'!r}"
                )
    assert not offenders, (
        "These bypass the shared date formatters, so dates can read "
        "differently across browser time zones. "
        "Use a helper from frontend/src/lib/format.ts:\n  " + "\n  ".join(offenders)
    )


def test_the_pinned_locale_puts_the_day_before_the_month() -> None:
    """The value itself, not just that one exists.

    ``en-US`` would satisfy the test above and still print 5/2/2026 for the
    second of May. The point is day-first and a spelled month.
    """
    text = FORMAT_TS.read_text(encoding="utf-8")
    m = re.search(rf"export const {LOCALE}\s*=\s*\"([^\"]+)\"", text)
    assert m, f"{LOCALE} is no longer declared in frontend/src/lib/format.ts"
    assert m.group(1) == "en-GB", (
        f"The display locale is now {m.group(1)!r}. If that is deliberate, update "
        "frontend/src/lib/format.test.ts, which asserts the rendered strings, and "
        "check the new one is day-first — this product is read in Australia."
    )


@pytest.mark.parametrize(
    "helper",
    ["fmtDate", "fmtDateLong", "fmtDayShort", "fmtMonth", "eventTimeFormatters"],
)
def test_the_shared_helpers_still_exist(helper: str) -> None:
    """A helper quietly renamed leaves the pages formatting dates by hand."""
    assert f"export function {helper}(" in FORMAT_TS.read_text(encoding="utf-8")


def test_no_page_extracts_viewer_local_calendar_fields() -> None:
    local_field = re.compile(r"\.get(?:Date|Month|FullYear|Hours|Minutes|Seconds|Day)\s*\(")
    offenders = [str(p.relative_to(SRC)) for p in _sources() if local_field.search(p.read_text())]
    assert not offenders, f"Viewer-local date fields bypass the shared formatters: {offenders}"


def test_schedule_run_times_use_the_stored_instant_not_the_local_label() -> None:
    text = (SRC / "pages" / "SchedulesPage.tsx").read_text()
    assert "const { fmtDayTime } = useEventTime();" in text
    assert "fmtDayTime(run.started_at)" in text
    assert "{run.local_started_at}" not in text


def test_release_build_stamps_record_utc_explicitly() -> None:
    release = SRC.parents[1] / "release"
    wrapper = (release / "build-package.ps1").read_text()
    text = (release / "build_package.py").read_text()
    # PowerShell delegates; the Python builder owns the clock and image stamp.
    assert "'build_package.py'" in wrapper and "& python @arguments" in wrapper
    assert "datetime.now(timezone.utc)" in text
    assert 'f"BUILD_TIME={now:%H:%M} UTC"' in text


def test_the_detector_recognises_the_shared_formatter() -> None:
    assert _formats_a_date(None, "DISPLAY_LOCALE, { ...options }", "d")
    assert _formats_a_date(None, "DISPLAY_LOCALE, { timeZone: UTC }", "d")
    assert not _formats_a_date(None, "", "count")
