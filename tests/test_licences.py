"""Copilot licences: seats bought, seats handed out, over time.

Four of these guard decisions that are invisible on the finished page and are
the whole reason the module exists. A day is several rows and has to be summed,
because Copilot ships inside more than one subscription and reading one row
understates the tenant by the size of the others. A day collection missed is
missing rather than zero, so the chart does not draw a cliff into the middle of
a flat line. The window and the record are different things, so a reader who
narrows to last week is still told when the history actually begins. And a row
collected before the subscription id was recorded is still counted, so the
breakdown adds up to the figure printed above it.
"""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta

import pytest

from api import licences, usage
from shared.models import LicenseCount, LicensedUser

#: Strant Heavy Industries collects daily; this is a day in the middle of it.
DAY = date(2026, 10, 1)

#: The two subscriptions the tenant holds that each grant Copilot.
M365 = "f1b2c3d4-0001-4a00-9000-000000000001"
SALES = "f1b2c3d4-0002-4a00-9000-000000000002"


def _count(
    session,
    day: date,
    *,
    seats: int,
    assigned: int,
    sku_id: str | None = M365,
    sku_name: str | None = "Microsoft 365 Copilot",
    suspended: int = 0,
    warning: int = 0,
    locked_out: int = 0,
    status: str | None = "Enabled",
) -> None:
    """One ``license_counts`` row: one subscription, on one day."""
    session.add(
        LicenseCount(
            recorded_date=day,
            sku_id=sku_id,
            sku_name=sku_name,
            status=status,
            enabled=seats,
            allocated=assigned,
            available=seats - assigned,
            suspended=suspended,
            warning=warning,
            locked_out=locked_out,
        )
    )


async def _two_subscriptions(session, day: date = DAY) -> None:
    """The shape the module exists for: one day, two granting subscriptions."""
    _count(session, day, seats=100, assigned=80)
    _count(
        session,
        day,
        seats=50,
        assigned=30,
        sku_id=SALES,
        sku_name="Microsoft 365 Copilot for Sales",
    )
    await session.commit()


@pytest.mark.asyncio
async def test_a_day_is_summed_across_its_subscriptions_not_read_from_one_row(session):
    """Strant Heavy Industries holds Microsoft 365 Copilot and Copilot for
    Sales, so 1 October is two rows. Reading either one as the day understates
    the tenant by the size of the other — 100 seats or 50 instead of 150."""
    await _two_subscriptions(session)

    report = await licences.licence_report(session)
    assert len(report["history"]) == 1
    day = report["history"][0]
    assert day["date"] == "2026-10-01"
    assert day["seats"] == 150
    assert day["assigned"] == 110
    assert day["unassigned"] == 40
    assert day["subscriptions"] == 2

    s = report["summary"]
    assert s["seats"] == 150
    assert s["assigned"] == 110
    assert s["unassigned"] == 40
    assert s["subscriptions"] == 2
    assert s["as_at"] == "2026-10-01"


@pytest.mark.asyncio
async def test_the_assigned_share_is_rounded_and_absent_when_there_are_no_seats(session):
    await _two_subscriptions(session)

    report = await licences.licence_report(session)
    # 110 of 150 is 73.333…, and the page shows one decimal place.
    assert report["summary"]["assigned_pct"] == pytest.approx(73.3, abs=0.01)
    assert report["history"][0]["assigned_pct"] == pytest.approx(73.3, abs=0.01)


@pytest.mark.asyncio
async def test_a_day_with_no_seats_has_no_share_rather_than_zero_percent(session):
    """A subscription that lapsed to nothing has no share to report. Nought per
    cent would read as "nobody is using it" when the truth is there is nothing
    to use, and it would divide by zero getting there."""
    _count(session, DAY, seats=0, assigned=0, status="Suspended")
    await session.commit()

    report = await licences.licence_report(session)
    assert report["summary"]["seats"] == 0
    assert report["summary"]["assigned_pct"] is None
    assert report["history"][0]["assigned_pct"] is None


@pytest.mark.asyncio
async def test_a_day_collection_missed_is_missing_not_zero(session):
    """Collection ran on the 1st, the 2nd and the 5th. The 3rd and the 4th are
    gaps: counted and said, and kept out of the series, because a zero plotted
    there draws a cliff into the middle of a flat line."""
    for day, seats in ((DAY, 150), (DAY + timedelta(days=1), 150), (DAY + timedelta(days=4), 160)):
        _count(session, day, seats=seats, assigned=120)
    await session.commit()

    report = await licences.licence_report(session)
    assert [d["date"] for d in report["history"]] == [
        "2026-10-01",
        "2026-10-02",
        "2026-10-05",
    ]
    assert report["summary"]["days_recorded"] == 3
    assert report["summary"]["days_missing"] == 2
    # Nothing zero-filled: every row carries a reading somebody collected.
    assert all(d["seats"] > 0 for d in report["history"])


@pytest.mark.asyncio
async def test_a_tenant_that_has_never_collected_a_licence_count_answers_calmly(session):
    """The first run of a fresh install, and the page it draws. Nothing raises,
    nothing is invented, and the dates say there is no history rather than
    naming today."""
    report = await licences.licence_report(session)

    assert report["history"] == []
    assert report["subscriptions"] == []
    s = report["summary"]
    assert s["as_at"] is None
    assert s["history_from"] is None
    assert s["history_to"] is None
    assert s["window_from"] is None
    assert s["seats"] == 0
    assert s["assigned"] == 0
    assert s["unassigned"] == 0
    assert s["assigned_pct"] is None
    assert s["subscriptions"] == 0
    assert s["seats_change"] == 0
    assert s["assigned_change"] == 0
    assert s["days_recorded"] == 0
    assert s["days_missing"] == 0
    assert s["holders"] == 0
    assert s["holders_gap"] == 0


@pytest.mark.asyncio
async def test_the_dates_narrow_the_history_while_the_record_keeps_its_own_edges(session):
    """A reader who narrows to three days in the middle still has to be told
    the record starts in September and runs to October — otherwise the chart
    looks like the whole of what was ever collected."""
    for i in range(10):
        _count(session, date(2026, 9, 25) + timedelta(days=i), seats=100 + i, assigned=80)
    await session.commit()

    report = await licences.licence_report(
        session, date_from=date(2026, 9, 28), date_to=date(2026, 9, 30)
    )
    assert [d["date"] for d in report["history"]] == [
        "2026-09-28",
        "2026-09-29",
        "2026-09-30",
    ]
    s = report["summary"]
    assert s["window_from"] == "2026-09-28"
    assert s["as_at"] == "2026-09-30"
    # The record itself is wider than the window, and says so.
    assert s["history_from"] == "2026-09-25"
    assert s["history_to"] == "2026-10-04"


@pytest.mark.asyncio
async def test_a_window_with_nothing_in_it_is_not_a_tenant_with_nothing_in_it(session):
    """Narrowing to a fortnight before the first collection run is a different
    answer from "this tenant has never collected anything", and the page can
    only tell them apart if the record's own dates survive the empty window."""
    for i in range(5):
        _count(session, DAY + timedelta(days=i), seats=150, assigned=110)
    await session.commit()

    report = await licences.licence_report(
        session, date_from=date(2026, 1, 1), date_to=date(2026, 1, 31)
    )
    assert report["history"] == []
    assert report["subscriptions"] == []
    s = report["summary"]
    assert s["as_at"] is None
    assert s["seats"] == 0
    assert s["window_from"] is None
    assert s["days_recorded"] == 0
    # The record is still there, and is what the page says instead.
    assert s["history_from"] == "2026-10-01"
    assert s["history_to"] == "2026-10-05"


@pytest.mark.asyncio
async def test_opening_the_page_shows_half_a_year_not_every_day_since_installation(session):
    """A tenant two years in would otherwise draw seven hundred days the moment
    somebody clicked Licences, with the days indistinguishable from each other.
    The record's first day is still named, so nothing looks lost."""
    old = DAY - timedelta(days=400)
    edge = DAY - timedelta(days=licences.DEFAULT_DAYS - 1)
    _count(session, old, seats=60, assigned=40)
    _count(session, edge, seats=120, assigned=90)
    _count(session, DAY, seats=150, assigned=110)
    await session.commit()

    report = await licences.licence_report(session)
    days = [d["date"] for d in report["history"]]
    assert old.isoformat() not in days
    # The oldest day inside the default window is the window's first day.
    assert days == [edge.isoformat(), DAY.isoformat()]
    s = report["summary"]
    assert s["window_from"] == edge.isoformat()
    # …and the reader is still told the record goes back further than that.
    assert s["history_from"] == old.isoformat()
    assert s["history_to"] == DAY.isoformat()


@pytest.mark.asyncio
async def test_the_breakdown_is_biggest_first_and_counts_the_subscription_nobody_recorded(
    session,
):
    """A row collected before migration 0016 has no subscription id and nothing
    can recover it. It is still a real subscription with real seats, so it is
    named "Not recorded" and kept — dropped, the breakdown would be quietly
    smaller than the total printed above it."""
    _count(session, DAY, seats=50, assigned=30, sku_id=SALES,
           sku_name="Microsoft 365 Copilot for Sales")
    _count(session, DAY, seats=100, assigned=80)
    _count(session, DAY, seats=25, assigned=20, sku_id=None, sku_name=None)
    await session.commit()

    report = await licences.licence_report(session)
    subs = report["subscriptions"]
    assert [s["seats"] for s in subs] == [100, 50, 25]
    assert [s["name"] for s in subs] == [
        "Microsoft 365 Copilot",
        "Microsoft 365 Copilot for Sales",
        licences.UNRECORDED_SUBSCRIPTION,
    ]

    unrecorded = subs[-1]
    assert unrecorded["sku_id"] is None
    assert unrecorded["recorded"] is False
    assert subs[0]["recorded"] is True
    assert unrecorded["assigned"] == 20
    assert unrecorded["unassigned"] == 5
    assert unrecorded["assigned_pct"] == pytest.approx(80.0, abs=0.01)

    # The whole point of keeping it: the breakdown adds up to the day.
    assert sum(s["seats"] for s in subs) == report["summary"]["seats"] == 175
    assert sum(s["assigned"] for s in subs) == report["summary"]["assigned"] == 130
    assert report["summary"]["subscriptions"] == 3


@pytest.mark.asyncio
async def test_the_breakdown_describes_the_latest_day_in_the_window(session):
    """Not the latest day collected: a reader who narrowed to September is
    asking what the subscriptions looked like then."""
    _count(session, date(2026, 9, 30), seats=100, assigned=70)
    _count(session, DAY, seats=150, assigned=110, sku_id=SALES,
           sku_name="Microsoft 365 Copilot for Sales")
    await session.commit()

    report = await licences.licence_report(session, date_to=date(2026, 9, 30))
    assert report["summary"]["as_at"] == "2026-09-30"
    assert [s["name"] for s in report["subscriptions"]] == ["Microsoft 365 Copilot"]
    assert report["subscriptions"][0]["seats"] == 100


@pytest.mark.asyncio
async def test_licence_holders_sit_beside_assigned_seats_because_they_differ(session):
    """A seat assigned inside a bundle with Copilot switched off is on the
    invoice and is not a licence holder. The two figures answer different
    questions, and a tenant where they differ is paying for something nobody
    can use — which is the gap, spelled out rather than left to subtraction."""
    await _two_subscriptions(session)
    for i in range(95):
        session.add(LicensedUser(user_id=f"shi-{i}@strantheavy.example"))
    await session.commit()

    s = (await licences.licence_report(session))["summary"]
    assert s["assigned"] == 110
    assert s["holders"] == 95
    assert s["holders_gap"] == 15


@pytest.mark.asyncio
async def test_the_holder_count_is_only_comparable_on_the_day_it_was_taken(session):
    """``licensed_users`` is wiped and rewritten every sync, so it is always
    now and never moves with the chosen window. Narrow the dates to an older
    day and the seats are that day's while the holders are still today's — the
    difference between them is the time between the two readings, not a
    licensing gap. The report says which day each came from and refuses to
    call them comparable, so the page can hold the subtraction back."""
    _count(session, DAY, seats=100, assigned=80)
    _count(session, DAY + timedelta(days=30), seats=160, assigned=140)
    for i in range(95):
        session.add(LicensedUser(user_id=f"shi-{i}@strantheavy.example"))
    await session.commit()

    # The holder snapshot is stamped now, not on either collected day.
    s = (await licences.licence_report(session, date_to=DAY))["summary"]
    assert s["as_at"] == DAY.isoformat()
    assert s["holders"] == 95
    assert s["holders_as_at"] is not None
    assert s["holders_as_at"] != s["as_at"]
    assert s["holders_comparable"] is False


@pytest.mark.asyncio
async def test_a_tenant_with_no_holders_yet_says_so_rather_than_claiming_a_day(session):
    """Nothing collected into the directory snapshot means there is no day to
    date the figure to, and the page must not invent one."""
    _count(session, DAY, seats=100, assigned=80)
    await session.commit()

    s = (await licences.licence_report(session))["summary"]
    assert s["holders"] == 0
    assert s["holders_as_at"] is None
    assert s["holders_comparable"] is False


@pytest.mark.asyncio
async def test_movement_across_the_window_is_a_figure_not_something_read_off_a_chart(
    session,
):
    """"We bought fifty more seats in March" should be a number on the page."""
    _count(session, DAY, seats=100, assigned=80)
    _count(session, DAY + timedelta(days=1), seats=120, assigned=85)
    _count(session, DAY + timedelta(days=2), seats=150, assigned=110)
    await session.commit()

    s = (await licences.licence_report(session))["summary"]
    assert s["seats_change"] == 50
    assert s["assigned_change"] == 30


@pytest.mark.asyncio
async def test_seats_given_back_are_a_negative_change(session):
    """A renewal that cut the seat count reads as a fall, not as nothing."""
    _count(session, DAY, seats=150, assigned=110)
    _count(session, DAY + timedelta(days=1), seats=150, assigned=100)
    _count(session, DAY + timedelta(days=2), seats=120, assigned=95)
    await session.commit()

    s = (await licences.licence_report(session))["summary"]
    assert s["seats_change"] == -30
    assert s["assigned_change"] == -15


@pytest.mark.asyncio
async def test_a_single_day_has_not_moved_and_has_no_gaps(session):
    """One reading is one reading. The change is nought rather than the day's
    own total, and a day cannot be missing from a run of one."""
    await _two_subscriptions(session)

    s = (await licences.licence_report(session))["summary"]
    assert s["seats_change"] == 0
    assert s["assigned_change"] == 0
    assert s["days_recorded"] == 1
    assert s["days_missing"] == 0


@pytest.mark.asyncio
async def test_the_history_export_is_a_spreadsheet_a_person_can_read(session):
    _count(session, DAY, seats=100, assigned=80, suspended=2, warning=1, locked_out=3)
    _count(session, DAY + timedelta(days=1), seats=150, assigned=110)
    await session.commit()

    report = await licences.licence_report(session)
    header, rows = licences.licence_history_csv(report)
    assert header[0] == "Date"
    assert len(rows) == len(report["history"]) == 2
    assert all(len(r) == len(header) for r in rows)
    assert rows[0] == ["2026-10-01", 100, 80, 20, 80.0, 2, 1, 3, 1]

    text = "".join(usage.csv_rows(header, rows))
    out = list(csv.reader(io.StringIO(text[len(usage.BOM):])))
    assert out[0] == header
    assert len(out) == 3
    assert out[1][0] == "2026-10-01"
    assert len(out[1]) == len(header)


@pytest.mark.asyncio
async def test_the_subscriptions_export_is_one_row_a_subscription(session):
    _count(session, DAY, seats=100, assigned=80)
    _count(session, DAY, seats=25, assigned=20, sku_id=None, sku_name=None)
    await session.commit()

    report = await licences.licence_report(session)
    header, rows = licences.subscriptions_csv(report)
    assert header[0] == "Subscription"
    assert len(rows) == len(report["subscriptions"]) == 2
    assert all(len(r) == len(header) for r in rows)
    assert rows[0] == ["Microsoft 365 Copilot", M365, 100, 80, 20, 80.0, "Enabled"]
    # The unrecorded one is in the spreadsheet too, named rather than blank.
    assert rows[1][0] == licences.UNRECORDED_SUBSCRIPTION
    assert rows[1][1] is None

    text = "".join(usage.csv_rows(header, rows))
    out = list(csv.reader(io.StringIO(text[len(usage.BOM):])))
    assert out[0] == header
    assert len(out[1]) == len(header)
