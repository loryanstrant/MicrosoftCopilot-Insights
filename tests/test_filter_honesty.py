"""The shared bar must say which filters a page honours.

Schedules now applies dates through its own endpoint, while stored Wastage
findings still ignore dates. Both pages hide Task type and accept carried-over
choices without applying them. The guards pin backend behaviour to the notes
and controls so neither side silently promises a filter the other does not use.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

from api import metrics
from api.metrics import TaskFilter
from shared.models import EntraUser, Finding, Schedule

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_SRC = REPO_ROOT / "frontend" / "src"
FILTER_BAR_TSX = FRONTEND_SRC / "components" / "FilterBar.tsx"
SCHEDULES_PAGE_TSX = FRONTEND_SRC / "pages" / "SchedulesPage.tsx"
WASTAGE_PAGE_TSX = FRONTEND_SRC / "pages" / "WastagePage.tsx"

#: Both schedules ran in October 2026 — well clear of the window the date-range
#: tests choose, so "the window could not contain the seeded rows" is a fact
#: about the data, not just about what the query happens to read.
SCHEDULE_WINDOW = (
    datetime(2026, 10, 1, tzinfo=timezone.utc),
    datetime(2026, 10, 20, tzinfo=timezone.utc),
)
#: January 2026, entirely before either schedule's first run.
OUTSIDE_WINDOW = (date(2026, 1, 1), date(2026, 1, 31))


async def _seed_owners(session) -> None:
    """Alice and Bob, the two people whose schedules and findings below belong
    to. Real departments, so the positive-control test further down has
    something to narrow to besides a user_id."""
    session.add_all(
        [
            EntraUser(user_id="alice", display_name="Alice", department="Finance"),
            EntraUser(user_id="bob", display_name="Bob", department="Operations"),
        ]
    )


async def _seed_schedules_only(session) -> None:
    """One schedule each, one of each ``kind`` the schedules table itself
    uses (``scheduled`` / ``repeated`` — a different vocabulary from
    ``TaskFilter.kinds``'s task-type strings, which is exactly why a value from
    one is meaningless read against the other). Assumes the owners already
    exist."""
    session.add_all(
        [
            Schedule(
                schedule_id="sch-alice",
                user_id="alice",
                kind="scheduled",
                brief="Summarise this week's expense claims.",
                cadence="weekly",
                cadence_label="Every Monday",
                runs=5,
                first_run=SCHEDULE_WINDOW[0],
                last_run=SCHEDULE_WINDOW[1],
                active=True,
            ),
            Schedule(
                schedule_id="sch-bob",
                user_id="bob",
                kind="repeated",
                brief="Check the overnight batch logs.",
                cadence="irregular",
                cadence_label="As needed",
                runs=3,
                first_run=SCHEDULE_WINDOW[0],
                last_run=SCHEDULE_WINDOW[1],
                active=True,
            ),
        ]
    )


async def _seed_findings_only(session) -> None:
    """One finding each, of two different kinds — neither one about a
    schedule, since the point is that ``findings`` has no date, task-type or
    app column at all for a filter to read. Assumes the owners already
    exist."""
    session.add_all(
        [
            Finding(
                finding_id="find-alice",
                kind="empty_runs",
                severity="high",
                user_id="alice",
                title="Schedule finds nothing most runs",
                detail="4 of the last 5 runs produced no result.",
                suggestion="Turn the schedule off or change its brief.",
                weight=4,
            ),
            Finding(
                finding_id="find-bob",
                kind="off_hours",
                severity="medium",
                user_id="bob",
                title="Schedule runs outside working hours",
                detail="Every run happens at 3am.",
                suggestion="Move the schedule to working hours.",
                weight=3,
            ),
        ]
    )


async def _seed_schedules(session) -> None:
    """``_seed_schedules_only`` plus the owners it joins against, for the
    tests that only need schedules."""
    await _seed_owners(session)
    await session.flush()
    await _seed_schedules_only(session)


async def _seed_findings(session) -> None:
    """``_seed_findings_only`` plus the owners it joins against, for the
    tests that only need findings."""
    await _seed_owners(session)
    await session.flush()
    await _seed_findings_only(session)


# --- the back end: task type is ignored; Schedules honours dates -----------


async def test_schedules_ignore_task_type_because_the_control_is_hidden(session) -> None:
    """Current, honest behaviour: ``/metrics/schedules`` reads
    ``_owner_conditions`` alone, which has no condition for ``TaskFilter.kinds``
    at all. This is **not** an assertion that ignoring *Task type* is the right
    design — it is the assertion that the back end and the bar agree about what
    the back end does, which is what lets the bar hide the control instead of
    lying about it.

    If this test starts failing because ``schedules_list`` learned to honour
    ``kinds``, the fix is not to revert that change — it is to flip
    ``showKinds`` in ``frontend/src/components/FilterBar.tsx`` so the control
    comes back for ``subject="schedules"``, and to update this test to match.
    """
    await _seed_schedules(session)
    await session.commit()

    plain = await metrics.schedules_list(session, f=TaskFilter())
    typed_only = await metrics.schedules_list(session, f=TaskFilter(kinds=["typed"]))
    scheduled_only = await metrics.schedules_list(session, f=TaskFilter(kinds=["scheduled"]))

    # The schedules are really there, so "identical" below is not three empty
    # lists agreeing with each other.
    assert len(plain) == 2
    assert plain == typed_only, "Task type narrowed /metrics/schedules — un-hide the control in FilterBar.tsx"
    assert plain == scheduled_only, "Task type narrowed /metrics/schedules — un-hide the control in FilterBar.tsx"


async def test_findings_ignore_task_type_because_the_control_is_hidden(session) -> None:
    """The same claim as above, for ``/metrics/findings``. ``findings`` has
    even less to filter on than ``schedules`` — no date, no app, not even an
    exclusion flag — so there is doubly no honest way for ``kinds`` to narrow
    it."""
    await _seed_findings(session)
    await session.commit()

    plain = await metrics.findings_list(session, f=TaskFilter())
    typed_only = await metrics.findings_list(session, f=TaskFilter(kinds=["typed"]))
    scheduled_only = await metrics.findings_list(session, f=TaskFilter(kinds=["scheduled"]))

    assert len(plain) == 2
    assert plain == typed_only, "Task type narrowed /metrics/findings — un-hide the control in FilterBar.tsx"
    assert plain == scheduled_only, "Task type narrowed /metrics/findings — un-hide the control in FilterBar.tsx"


async def test_schedules_honour_the_date_range(session) -> None:
    """The page endpoint now selects run spans, and the obsolete warning is gone.

    The undated internal metrics reader remains unchanged for Cost and personal
    callers; this guard follows the endpoint the Schedules page actually uses.
    """
    from api.routers.metrics import get_schedules

    await _seed_schedules(session)
    await session.commit()
    plain = await get_schedules(f=TaskFilter(), include_repeated=True, session=session, reader=True)
    dated = await get_schedules(
        f=TaskFilter(date_from=OUTSIDE_WINDOW[0], date_to=OUTSIDE_WINDOW[1]),
        include_repeated=True, session=session, reader=True,
    )
    assert len(plain) == 2
    assert dated == []
    assert _note_for(_record_block(FILTER_BAR_TSX.read_text(), "DATE_NOTE"), "schedules") is None


async def test_findings_ignore_the_date_range(session) -> None:
    """``findings`` carries no date column at all, so no window can honestly
    narrow it — unlike Wastage's *other* half, the unused-licence figure
    (``api/routers/metrics.py::get_unused_licence_finding``), which keeps the
    dates on purpose. ``DATE_NOTE["findings"]`` says which half."""
    await _seed_findings(session)
    await session.commit()

    plain = await metrics.findings_list(session, f=TaskFilter())
    dated = await metrics.findings_list(
        session, f=TaskFilter(date_from=OUTSIDE_WINDOW[0], date_to=OUTSIDE_WINDOW[1])
    )

    assert len(plain) == 2
    assert plain == dated, "The date range narrowed /metrics/findings — update DATE_NOTE['findings'] in FilterBar.tsx"


# --- the positive control: the person slicers are not also dead ------------


async def test_the_person_slicers_still_narrow_both_lists(session) -> None:
    """Without this, the four tests above would also pass if somebody had
    broken ``_owner_conditions`` into doing nothing at all — an empty
    ``conds`` list narrows by exactly as much as a ``kinds`` or date filter
    that was never wired up. Choosing Alice has to drop Bob's schedule and
    finding from both lists, which is the one slicer ``docs/parity.md`` row 33
    does **not** forbid here."""
    await _seed_owners(session)
    await session.flush()
    await _seed_schedules_only(session)
    await _seed_findings_only(session)
    await session.commit()

    alice_schedules = await metrics.schedules_list(session, f=TaskFilter(users=["alice"]))
    assert {r["schedule_id"] for r in alice_schedules} == {"sch-alice"}

    alice_findings = await metrics.findings_list(session, f=TaskFilter(users=["alice"]))
    assert {r["finding_id"] for r in alice_findings} == {"find-alice"}

    # And the department slicer, which reaches the same two tables through the
    # same join.
    finance_schedules = await metrics.schedules_list(session, f=TaskFilter(departments=["Finance"]))
    assert {r["schedule_id"] for r in finance_schedules} == {"sch-alice"}


# --- the front end: the bar hides exactly what the back end ignores --------


def _record_block(text: str, name: str) -> str:
    """The body of a ``const NAME: Record<RowSubject, string | null> = { ... };``
    declaration, so the two notes can be checked without a TypeScript parser —
    the values are plain string literals with no nested braces, so the text
    between the opening brace and the first ``\\n};`` is the whole thing."""
    m = re.search(rf"const {name}\s*:[^=]*=\s*\{{(.*?)\n\}};", text, re.DOTALL)
    assert m, f"{name} is no longer declared the way frontend/src/components/FilterBar.tsx used to declare it"
    return m.group(1)


def _note_for(block: str, key: str) -> str | None:
    """The value given to one key inside a ``_record_block`` — ``None`` if the
    key maps to the literal ``null``."""
    m = re.search(rf'{key}:\s*\n?\s*(null|"((?:[^"\\]|\\.)*)")', block)
    assert m, f"{key!r} is missing from this note map entirely"
    return m.group(2) if m.group(1) != "null" else None


def test_the_front_end_hides_exactly_the_control_the_back_end_ignores() -> None:
    """Parses ``FilterBar.tsx``, ``SchedulesPage.tsx`` and ``WastagePage.tsx``
    as text rather than running them — the same approach ``tests/
    test_date_format.py`` and ``tests/test_references.py`` take for a source
    file, because what is being checked *is* the source: a guard present or
    absent, a prop passed or not. Four separate ways this could drift back
    open, each with its own assertion and its own failure message."""
    bar = FILTER_BAR_TSX.read_text(encoding="utf-8")
    schedules_page = SCHEDULES_PAGE_TSX.read_text(encoding="utf-8")
    wastage_page = WASTAGE_PAGE_TSX.read_text(encoding="utf-8")

    # 1. RowSubject still names both pages. Dropping one from the union type
    #    would make `subject="schedules"` (or "findings") a type error at the
    #    call site rather than silently doing nothing — but the union is what
    #    the maps below are keyed on, so it has to list both.
    row_subject = re.search(r'export type RowSubject\s*=\s*([^;]+);', bar)
    assert row_subject, "RowSubject is no longer declared in frontend/src/components/FilterBar.tsx"
    for subject in ('"schedules"', '"findings"'):
        assert subject in row_subject.group(1), (
            f"RowSubject dropped {subject} — if that page stopped existing, delete "
            "the matching case from this test too; otherwise add it back"
        )

    # 2. The Task type MultiSelect is gated by showKinds, not unconditional.
    #    An ungated <MultiSelect label="Task type" would mean the control is
    #    drawn on every page again, including the two that cannot honour it.
    guarded = re.search(r'\{showKinds\s*&&\s*\(\s*<MultiSelect\s+label="Task type"', bar)
    assert guarded, (
        "The Task type MultiSelect in FilterBar.tsx is no longer wrapped in "
        "`{showKinds && (...)}` — Schedules and Wastage would show a control "
        "that does nothing again. If schedules_list/findings_list now honour "
        "kinds, update showKinds instead of removing it."
    )

    # 3. Both pages actually pass a subject= prop — the gate above means
    #    nothing if nobody tells FilterBar which page it is on, because the
    #    default is "conversations" and the control would come back.
    for label, text in (("SchedulesPage.tsx", schedules_page), ("WastagePage.tsx", wastage_page)):
        assert re.search(r"<FilterBar\b[^>]*\bsubject=", text), (
            f"{label} no longer passes a subject= prop to <FilterBar — it would "
            'fall back to subject="conversations" and the Task type control '
            "would reappear on this Cowork-only page"
        )

    # 4. Both pages explain carried-over task types. Only Wastage still needs
    #    the partial-date warning: Schedules now honours the date range.
    kind_note = _record_block(bar, "KIND_NOTE")
    date_note = _record_block(bar, "DATE_NOTE")
    for subject in ("schedules", "findings"):
        note = _note_for(kind_note, subject)
        assert note, f"KIND_NOTE[{subject!r}] is null — this page hides the control without saying why"
    assert _note_for(date_note, "schedules") is None, "Schedules honours dates now; remove the obsolete warning"
    assert _note_for(date_note, "findings"), "Wastage still needs its partial-date explanation"
