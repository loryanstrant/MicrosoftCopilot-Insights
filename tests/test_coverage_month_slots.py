"""The activity pivot and the coverage check lay out the identical calendar.

``api.usage.usage_report`` used to build its monthly chart in two steps: run
:func:`api.usage._monthly`, take the months out of its rows, hand them to
:func:`api.collection_coverage.monthly_coverage`. That made the coverage check
the last serial step on a page whose other seven questions all run side by side
— measured at 0.85-1.05 s on the 620,709-conversation load test (issue #93) —
and it bought nothing but the month list, which ``_monthly`` had itself derived
from :func:`api.usage._month_keys`.

The coverage check now derives that list itself, from one ``MIN`` over the
selected conversation dates, inside the fan-out. Which makes the agreement
between the two lists a *property* rather than a fact of the control flow, and
this file is what holds the product to it: the months handed to the coverage
check are asserted equal to the months the pivot returned, for every shape of
date selection, including the shapes where one or both lists are empty and the
shapes where the selection contains no dated row at all.

Wrong if they ever diverge: the two are rendered slot for slot on one chart
(``frontend/src/pages/UsagePage.tsx`` keys its coverage lookup by month), so a
disagreement would label one month range with another month range's evidence
— a page showing two different calendars at once, which is worse than a slow
page.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from api import usage
from api.usage import AppFilter, _month_keys, _month_of, _monthly, _selected_months
from shared import db
from shared.collection_coverage import record_spans
from shared.models import Conversation, EntraUser, LicensedUser

#: Fixed so that an open upper bound — which resolves to "the current UTC
#: month" — is a stated month rather than whatever month the suite runs in.
TODAY = date(2027, 2, 4)


class FixedClock(datetime):
    """``api.usage.datetime`` with a frozen ``now``, as the month-gap tests do it."""

    @classmethod
    def now(cls, tz=None):
        return datetime(2027, 2, 4, tzinfo=timezone.utc)


def at(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


@pytest.fixture
def recorded_months(monkeypatch):
    """Every month list handed to the coverage check, in call order.

    Wrapped rather than replaced: the real check still runs, so a test can
    assert the list that was passed *and* read the coverage rows that came
    back. ``api.usage`` imports ``monthly_coverage`` by name, so patching the
    name in that module is what the seventh job actually calls.
    """
    seen: list[list[str]] = []
    real = usage.monthly_coverage

    async def spy(session, f, months, owners):
        seen.append(list(months))
        return await real(session, f, months, owners)

    monkeypatch.setattr(usage, "monthly_coverage", spy)
    return seen


async def _seed(session):
    """Activity in August, October and December 2026, and two undated rows.

    Three dated months two months apart, so a calendar built from the earliest
    one has to pad the quiet months in between rather than list only the months
    that have rows. The undated conversations are the fixture's point: a row
    with no ``conversation_date`` is collected activity that can name no month,
    and both sides must drop it — the pivot through its own ``IS NOT NULL``
    guard, the ``MIN`` through the same guard. ``user-03`` owns nothing but an
    undated row, which is the only way to select a non-empty population whose
    observed-month list is empty.

    Committed, so that a test may force the ``gather_reads`` fan-out open and
    have the fresh sessions see the fixture.
    """
    session.add_all([
        EntraUser(user_id="user-01", department="Operations"),
        EntraUser(user_id="user-02", department="Finance"),
        EntraUser(user_id="user-03", department="Finance"),
        LicensedUser(user_id="user-01"),
        LicensedUser(user_id="user-02"),
        LicensedUser(user_id="user-03"),
        Conversation(conversation_id="c-aug", user_id="user-01", app_name="Word",
                     conversation_date=date(2026, 8, 20)),
        Conversation(conversation_id="c-oct", user_id="user-02", app_name="Excel",
                     conversation_date=date(2026, 10, 2)),
        Conversation(conversation_id="c-oct-2", user_id="user-01", app_name="Word",
                     conversation_date=date(2026, 10, 30)),
        Conversation(conversation_id="c-dec", user_id="user-01", app_name="Word",
                     conversation_date=date(2026, 12, 11)),
        Conversation(conversation_id="c-undated", user_id="user-02", app_name="Word"),
        Conversation(conversation_id="c-undated-2", user_id="user-03", app_name="Word"),
    ])
    await record_spans(session, [("user-01", at("2026-07-31"), at("2026-11-01"))])
    await session.commit()


async def _report(session, f):
    """``usage_report`` against the frozen clock, so open bounds are stated."""
    from unittest.mock import patch

    with patch("api.usage.datetime", FixedClock):
        return await usage.usage_report(session, f=f)


# --- the agreement, selection shape by selection shape --------------------

#: Every shape of date selection, with the calendar each one should produce
#: against :func:`_seed` and :data:`TODAY`. Worked out by hand from the rules in
#: :func:`api.usage._month_keys` — explicit dates win, an open lower bound
#: starts at the earliest selected activity, an open upper bound reaches the
#: current UTC month — rather than read back out of the code.
SELECTIONS: list[tuple[str, AppFilter, list[str]]] = [
    (
        "no dates set: earliest activity through the current UTC month",
        AppFilter(),
        ["2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "2027-01", "2027-02"],
    ),
    (
        "both dates set: exactly the months they span, activity or not",
        AppFilter(date_from=date(2026, 9, 1), date_to=date(2026, 11, 30)),
        ["2026-09", "2026-10", "2026-11"],
    ),
    (
        "only date_from: from its month to the current one",
        AppFilter(date_from=date(2026, 10, 15)),
        ["2026-10", "2026-11", "2026-12", "2027-01", "2027-02"],
    ),
    (
        "only date_to: earliest activity *within the selection* to that month",
        AppFilter(date_to=date(2026, 9, 30)),
        ["2026-08", "2026-09"],
    ),
    (
        "only date_to, and it is before every row: one empty month, not a year",
        AppFilter(date_to=date(2026, 1, 31)),
        ["2026-01"],
    ),
    (
        "date_from later than every row: the empty months are still shown",
        AppFilter(date_from=date(2027, 1, 1)),
        ["2027-01", "2027-02"],
    ),
    (
        "a selection whose only row has no date at all",
        AppFilter(users=["user-03"]),
        ["2027-02"],
    ),
    (
        "a selection with nobody in it",
        AppFilter(users=["nobody"]),
        ["2027-02"],
    ),
    (
        "date_from after date_to: no calendar at all",
        AppFilter(date_from=date(2026, 9, 15), date_to=date(2026, 9, 14)),
        [],
    ),
]


@pytest.mark.parametrize(
    "f,expected", [(f, expected) for _, f, expected in SELECTIONS],
    ids=[name for name, _, _ in SELECTIONS],
)
async def test_the_coverage_check_is_given_the_months_the_pivot_produced(
    session, recorded_months, f, expected
):
    """The one property this change rests on, asserted three ways.

    The expected calendar is written out by hand, so this fails if the shared
    derivation starts producing a *different* list for both sides as well as if
    the two sides part company.
    """
    await _seed(session)

    report = await _report(session, f)

    assert [m["month"] for m in report["monthly"]] == expected
    assert recorded_months == [expected]
    # And what reached the page, which is what the chart keys off: one evidence
    # row per activity row, in the same order.
    assert [r["month"] for r in report["monthly_coverage"]] == expected


async def test_the_months_agree_on_an_empty_database(session, recorded_months):
    """No conversations, no licences, no directory — nothing seeded at all.

    The case where ``MIN(conversation_date)`` is NULL and the pivot's own
    ``GROUP BY`` returns no groups, which have to mean the same thing: an
    unbounded selection falls back to the current UTC month on both sides, and
    a selection that spans no month produces an empty list on both.
    """
    report = await _report(session, AppFilter())

    assert [m["month"] for m in report["monthly"]] == ["2027-02"]
    assert recorded_months == [["2027-02"]]
    assert [r["month"] for r in report["monthly_coverage"]] == ["2027-02"]
    # Nobody to have read anything about, so the month cannot be called a
    # verified zero — the figures the page would show, not just the slots.
    assert report["monthly_coverage"][0]["state"] == "unverified"
    assert report["monthly_coverage"][0]["people"] == 0

    empty_span = AppFilter(date_from=date(2026, 9, 15), date_to=date(2026, 9, 14))
    report = await _report(session, empty_span)
    assert report["monthly"] == []
    assert report["monthly_coverage"] == []
    assert recorded_months[-1] == []


# --- the same property without the report, over the non-date slicers -------
# The list above varies the dates, because the dates are what ``_month_keys``
# reads. These vary everything else, because the *population* is what the two
# queries could disagree about: ``_selected_months`` has to apply the identical
# filter and the identical NULL-date guard that ``_monthly``'s two queries
# apply, or a cut whose earliest row is excluded by one side and not the other
# would start its calendar a month early.


@pytest.mark.parametrize("f", [
    AppFilter(),
    AppFilter(users=["user-01"]),
    AppFilter(users=["user-02"]),
    AppFilter(users=["user-03"]),
    AppFilter(exclude_users=["user-01"]),
    AppFilter(departments=["Finance"]),
    AppFilter(departments=["Operations"]),
    AppFilter(apps=["Word"]),
    AppFilter(apps=["Excel"]),
    AppFilter(include_excluded=True),
    AppFilter(kinds=["typed"]),
    AppFilter(kinds=["scheduled"]),
    AppFilter(date_from=date(2026, 10, 3), date_to=date(2026, 10, 29)),
    AppFilter(apps=["Excel"], date_to=date(2026, 12, 31)),
])
async def test_one_min_names_the_same_calendar_as_the_whole_pivot(session, f):
    """:func:`_selected_months` against the pivot it replaced, cut by cut."""
    await _seed(session)

    from_pivot = [m["month"] for m in await _monthly(session, f, [], today=TODAY)]

    assert await _selected_months(session, f, today=TODAY) == from_pivot


@pytest.mark.parametrize("f", [
    AppFilter(date_from=date(2026, 9, 1)),
    AppFilter(date_from=date(2026, 9, 1), date_to=date(2026, 11, 30)),
    AppFilter(date_from=date(2026, 9, 15), date_to=date(2026, 9, 14)),
])
async def test_a_selection_with_its_own_lower_bound_costs_no_query(
    session, monkeypatch, f
):
    """``date_from`` makes the earliest observed month irrelevant, so it is not
    asked for: :func:`_month_keys` reads ``observed`` only to fill an open
    lower bound. Wrong if the scan is run anyway — a scan whose result is
    discarded, on the common case where somebody has used the date slicer. The
    calendar is still asserted, by the parametrised cases above and here, so
    this cannot pass by skipping the query *and* the answer."""
    await _seed(session)
    asked = []

    async def noted_scalar(*args, **kwargs):
        asked.append(args)
        raise AssertionError("the earliest-activity scan should not have run")

    months = [m["month"] for m in await _monthly(session, f, [], today=TODAY)]
    monkeypatch.setattr(session, "scalar", noted_scalar)

    assert await _selected_months(session, f, today=TODAY) == months
    assert asked == []


async def test_an_undated_row_cannot_pull_the_calendar_earlier(session):
    """The NULL-date guard, stated as the failure it prevents.

    ``MIN`` ignores NULLs, so dropping the guard would not change this
    fixture's answer — it would change it on a database where the only selected
    rows are undated, by leaving the aggregate NULL for a different reason. The
    assertion that matters is the pair: ``user-03`` owns one undated
    conversation and gets the no-activity calendar, while ``user-02`` owns an
    undated row *and* a dated one and gets a calendar that starts at the dated
    one.
    """
    await _seed(session)

    assert await _selected_months(session, AppFilter(users=["user-03"]), today=TODAY) == ["2027-02"]
    assert await _selected_months(session, AppFilter(users=["user-02"]), today=TODAY) == [
        "2026-10", "2026-11", "2026-12", "2027-01", "2027-02",
    ]


# --- the two sides must not part company on the clock either ---------------


async def test_both_month_lists_are_resolved_against_one_clock_reading(
    session, recorded_months, monkeypatch
):
    """An open upper bound reaches "the current UTC month", and the pivot and
    the coverage check now ask for that independently and concurrently.

    So ``usage_report`` reads the clock once and hands the same date to both.
    Wrong if either job reads it again: the two would disagree by one slot for
    whatever fraction of a second a request straddles midnight on the first of
    a month — once a month, in production, and never in a test anybody could
    write afterwards. The clock here advances a month on its *second* reading,
    so a job that takes its own reading sees February and the other sees March.
    """
    await _seed(session)
    readings = [
        datetime(2027, 2, 28, 23, 59, 59, tzinfo=timezone.utc),
        datetime(2027, 3, 1, 0, 0, 0, tzinfo=timezone.utc),
    ]

    class TickingClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return readings.pop(0) if len(readings) > 1 else readings[0]

    monkeypatch.setattr(usage, "datetime", TickingClock)
    report = await usage.usage_report(session, f=AppFilter())

    assert report["monthly"][-1]["month"] == "2027-02"
    assert recorded_months == [[m["month"] for m in report["monthly"]]]
    assert recorded_months[0][-1] == "2027-02"


# --- the concurrent path, which the SQLite suite otherwise never takes -----


async def test_the_seventh_job_says_the_same_thing_down_both_paths(
    session, monkeypatch
):
    """The coverage check as a ``gather_reads`` job, serial and then fanned out.

    ``shared.db.reads_run_concurrently`` is False on SQLite, so the suite only
    ever runs the seventh job serially — the same gap
    ``tests/test_gather_reads.py`` exists to close for the other pages. Forced
    open here, which is honest because :func:`_seed` commits.

    The fixture is deliberately not the all-unverified one
    ``tests/test_usage_scale_reads.py`` compares with: ``user-01`` has a real
    read span, and the selection is narrowed to that one person, so the
    coverage rows carry three different states and a comparison cannot pass by
    both sides being uniformly blank.
    """
    await _seed(session)
    f = AppFilter(users=["user-01"], date_from=date(2026, 7, 1), date_to=date(2026, 12, 31))

    serial = await _report(session, f)
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    concurrent = await _report(session, f)

    assert concurrent == serial
    # Guard against the comparison passing because both are empty, and pin the
    # evidence rather than only the slots. The span is 2026-07-31T00:00 to
    # 2026-11-01T00:00, and Graph excludes a read's lower bound: July is only
    # partly read, August to October are read end to end, and nothing proves
    # November or December was read at all.
    assert [r["month"] for r in serial["monthly_coverage"]] == [
        "2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12",
    ]
    assert [r["state"] for r in serial["monthly_coverage"]] == [
        "partial", "complete", "complete", "complete", "unverified", "unverified",
    ]
    assert serial["summary"]["conversations"] == 3


async def test_the_coverage_check_runs_inside_the_fan_out_not_after_it(
    session, monkeypatch
):
    """The speed claim itself, which no figure assertion can make.

    Every assertion above would still pass if somebody moved the coverage check
    back to a serial tail after :func:`shared.db.gather_reads` — the months
    would agree again, because they would agree by construction again, and the
    0.85-1.05 s this change exists to remove would be back with nothing red to
    show it. What distinguishes the two arrangements is *which session the
    check runs on*: a fan-out job is handed its own, and the tail ran on the
    caller's. So that is what is asserted, with the gate forced open so that
    there is a difference to see at all.
    """
    await _seed(session)
    sessions = []
    real = usage.monthly_coverage

    async def spy(s, f, months, owners):
        sessions.append(s)
        return await real(s, f, months, owners)

    monkeypatch.setattr(usage, "monthly_coverage", spy)
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)

    await usage.usage_report(session, f=AppFilter(date_to=date(2026, 12, 31)))

    assert len(sessions) == 1, "the coverage check should be asked exactly once"
    assert sessions[0] is not session


# --- the formatting, which is the other place they could disagree ----------


def test_a_month_label_is_the_cast_the_pivot_groups_by():
    """:func:`_month_of` against :data:`api.usage.MONTH`'s own text form.

    ``MONTH`` is ``substr(CAST(date AS TEXT), 1, 7)``, and SQLAlchemy stores a
    ``Date`` in SQLite as zero-padded ISO. So the label for a date must be the
    first seven characters of that date's ISO text and nothing else — notably
    not ``strftime("%Y-%m")``, which most C libraries leave unpadded below the
    year 1000 and which would therefore name a slot the pivot does not have.
    """
    assert _month_of(date(2026, 11, 3)) == "2026-11"
    assert _month_of(date(2026, 1, 31)) == "2026-01"
    assert _month_of("2026-01-31") == "2026-01"
    assert _month_of(date(999, 1, 2)) == "0999-01"
    assert _month_of(date(999, 1, 2)) == date(999, 1, 2).isoformat()[:7]


def test_the_earliest_label_is_the_label_of_the_earliest_date():
    """The monotonicity the single ``MIN`` relies on.

    The pivot takes the string minimum of its observed month labels; the
    replacement takes the label of the minimum date. Those are the same value
    only because mapping a date to zero-padded ``YYYY-MM`` preserves order —
    including across a year boundary and across the single-digit months, which
    are where an unpadded format would break it.
    """
    days = [
        date(2026, 9, 30), date(2026, 10, 1), date(2027, 1, 1),
        date(2026, 2, 3), date(2026, 12, 31), date(2026, 2, 28),
    ]
    assert min(_month_of(d) for d in days) == _month_of(min(days))
    # And that the calendar built from either is the same calendar.
    f = AppFilter()
    assert _month_keys(f, [_month_of(d) for d in days], today=TODAY) == _month_keys(
        f, [_month_of(min(days))], today=TODAY
    )
