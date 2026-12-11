"""Copilot licences: how many you pay for, how many are handed out, over time.

The collection half of this has existed since the first release. Every
collection run asks Graph for the tenant's subscriptions, keeps the ones
carrying the *Microsoft Copilot with Graph-grounded chat* service plan
(:mod:`worker.licensing` — a service plan rather than a list of SKU names,
because the list of names is wrong the day it is written), and writes one
``license_counts`` row per granting subscription per day
(:func:`worker.ingest.sync_license_counts`). This module is the reading half.

Three things decide the shape of everything below.

**A day is several rows, not one.** Copilot ships inside more than one
subscription, so a tenant can hold two or three that each grant it. Every
figure a reader sees is therefore a sum across that day's rows, and the one
mistake this module exists to prevent is reading a single row as the day.

**The history starts when collection did.** Microsoft does not backfill
subscription seat counts, so there is no way to learn what a tenant held
before this product first ran, and a backfill cannot reach further back
either. The page says where the history begins rather than drawing a line
that appears to start at zero.

**A missing day is missing, not zero.** If collection did not run on a
Tuesday, that Tuesday has no row. Plotting it as zero would draw a cliff into
the middle of a flat line, so gaps are counted, reported and left out of the
series.

What this page cannot do, and says so on screen: narrow to a person, a
department, a manager or a country. Graph reports subscription seats for the
tenant as a whole — there is no per-person axis in the data, and inventing one
by counting licence holders in a department would answer a different question
(who holds a licence) while looking like an answer to this one (how many seats
are paid for). The date range does apply, and narrows the history.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.models import LicenseCount, LicensedUser

#: Shown when a row predates migration 0016 and never recorded its subscription.
UNRECORDED_SUBSCRIPTION = "Not recorded"

#: How far back the history goes when the date slicer is empty. Half a year is
#: long enough to show a renewal or a bulk assignment and short enough that the
#: chart's days are still distinguishable from one another.
DEFAULT_DAYS = 180


def _pct(part: int, whole: int) -> float | None:
    """``part`` as a percentage of ``whole``, or ``None`` when there is no whole."""
    if not whole:
        return None
    return round(part * 100 / whole, 1)


async def _daily_totals(
    session: AsyncSession, *, date_from: date | None, date_to: date | None
) -> list[dict[str, Any]]:
    """One row per day in the window, summed across the day's subscriptions.

    Summed rather than taken from a row, because a tenant holding Microsoft 365
    Copilot *and* Copilot for Sales writes two rows for the same day and either
    one on its own understates the tenant by the size of the other.
    """
    q = select(
        LicenseCount.recorded_date.label("day"),
        func.sum(LicenseCount.enabled).label("seats"),
        func.sum(LicenseCount.allocated).label("assigned"),
        func.sum(LicenseCount.available).label("unassigned"),
        func.sum(LicenseCount.suspended).label("suspended"),
        func.sum(LicenseCount.warning).label("warning"),
        func.sum(LicenseCount.locked_out).label("locked_out"),
        func.count().label("subscriptions"),
    )
    if date_from:
        q = q.where(LicenseCount.recorded_date >= date_from)
    if date_to:
        q = q.where(LicenseCount.recorded_date <= date_to)
    rows = (
        await session.execute(
            q.group_by(LicenseCount.recorded_date).order_by(LicenseCount.recorded_date)
        )
    ).all()
    return [
        {
            "date": r.day.isoformat(),
            "seats": int(r.seats or 0),
            "assigned": int(r.assigned or 0),
            "unassigned": int(r.unassigned or 0),
            "suspended": int(r.suspended or 0),
            "warning": int(r.warning or 0),
            "locked_out": int(r.locked_out or 0),
            "subscriptions": int(r.subscriptions or 0),
            "assigned_pct": _pct(int(r.assigned or 0), int(r.seats or 0)),
        }
        for r in rows
    ]


async def _subscriptions_on(session: AsyncSession, day: date) -> list[dict[str, Any]]:
    """Each subscription recorded on one day, biggest first.

    A row from before migration 0016 has no subscription id. It is still
    returned — it is a real subscription with real seats — under
    :data:`UNRECORDED_SUBSCRIPTION`, so the seats add up to the day's total.
    Dropping it would make the breakdown quietly smaller than the figure
    printed above it.
    """
    rows = (
        await session.execute(
            select(LicenseCount).where(LicenseCount.recorded_date == day)
        )
    ).scalars().all()
    out = [
        {
            "sku_id": r.sku_id,
            "name": r.sku_name or UNRECORDED_SUBSCRIPTION,
            "recorded": r.sku_id is not None,
            "seats": int(r.enabled or 0),
            "assigned": int(r.allocated or 0),
            "unassigned": int(r.available or 0),
            "assigned_pct": _pct(int(r.allocated or 0), int(r.enabled or 0)),
            "status": r.status,
        }
        for r in rows
    ]
    out.sort(key=lambda s: (-s["seats"], s["name"]))
    return out


def _missing_days(history: list[dict[str, Any]]) -> int:
    """Days between the first and last reading that have no reading at all.

    Collection runs daily, so a gap means a run did not happen — the figure
    worth printing next to the chart, because a reader who cannot see the gaps
    will read the line across them as a measurement.
    """
    if len(history) < 2:
        return 0
    first = date.fromisoformat(history[0]["date"])
    last = date.fromisoformat(history[-1]["date"])
    return (last - first).days + 1 - len(history)


async def licence_report(
    session: AsyncSession,
    *,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict[str, Any]:
    """Seats bought, seats handed out and seats spare, over time.

    ``date_from`` and ``date_to`` come from the shared slicer at the top of
    every page. When neither is set the window is the last
    :data:`DEFAULT_DAYS` days, so opening the page does not draw every day
    since installation on a tenant that has been running for two years.

    The other shared slicers — person, department, manager, country — are not
    accepted, because there is nothing here to apply them to. The route hands
    them in and this ignores them; the page says that in its own words rather
    than leaving a filter that looks applied and is not.
    """
    if date_from is None and date_to is None:
        latest = await session.scalar(select(func.max(LicenseCount.recorded_date)))
        if latest is not None:
            date_from = latest - timedelta(days=DEFAULT_DAYS - 1)

    history = await _daily_totals(session, date_from=date_from, date_to=date_to)
    # The window can be empty while the tenant still has a history — somebody
    # narrowed to a fortnight before the first run. Those are different
    # answers and the page tells them apart, so both dates are fetched
    # unfiltered rather than inferred from the window.
    ever_first = await session.scalar(select(func.min(LicenseCount.recorded_date)))
    ever_last = await session.scalar(select(func.max(LicenseCount.recorded_date)))
    holders = await session.scalar(select(func.count()).select_from(LicensedUser)) or 0
    # When that count was taken. ``licensed_users`` is wiped and rewritten on
    # every sync, so it is always "now" and never moves with the window — a
    # reader who narrows the dates to last quarter would otherwise be comparing
    # last quarter's seats against today's licence holders and reading the time
    # gap between them as a licensing mismatch. Reported so the page can date
    # the figure and hold back the comparison when the two are not the same day.
    holders_at = await session.scalar(select(func.max(LicensedUser.captured_at)))

    latest = history[-1] if history else None
    earliest = history[0] if history else None
    subscriptions = (
        await _subscriptions_on(session, date.fromisoformat(latest["date"]))
        if latest
        else []
    )

    return {
        "history": history,
        "subscriptions": subscriptions,
        "summary": {
            # The latest reading inside the window, which is not necessarily
            # today: the figures are as at the day they were collected and the
            # page dates them rather than implying they are live.
            "as_at": latest["date"] if latest else None,
            "seats": latest["seats"] if latest else 0,
            "assigned": latest["assigned"] if latest else 0,
            "unassigned": latest["unassigned"] if latest else 0,
            "assigned_pct": latest["assigned_pct"] if latest else None,
            "suspended": latest["suspended"] if latest else 0,
            "warning": latest["warning"] if latest else 0,
            "locked_out": latest["locked_out"] if latest else 0,
            "subscriptions": latest["subscriptions"] if latest else 0,
            # Movement across the window, so "we bought 50 more seats in March"
            # is a figure rather than something to read off a chart by eye.
            "seats_change": (
                latest["seats"] - earliest["seats"] if latest and earliest else 0
            ),
            "assigned_change": (
                latest["assigned"] - earliest["assigned"] if latest and earliest else 0
            ),
            "window_from": earliest["date"] if earliest else None,
            "days_recorded": len(history),
            "days_missing": _missing_days(history),
            # Where the history begins and ends whatever the window is: a
            # reader who narrows to last week needs to know the record itself
            # only goes back to the first collection run.
            "history_from": ever_first.isoformat() if ever_first else None,
            "history_to": ever_last.isoformat() if ever_last else None,
            # People Graph says hold Copilot with the plan switched on, as at
            # the last collection. Deliberately alongside "assigned" rather
            # than instead of it: a seat assigned inside a bundle with Copilot
            # switched off is consumed on the invoice and is not a licence
            # holder, so the two figures answer different questions and a
            # tenant where they differ is a tenant paying for something nobody
            # can use.
            "holders": int(holders),
            "holders_gap": (latest["assigned"] - int(holders)) if latest else 0,
            # The day the holder count was taken, and whether that is the same
            # day as the seat figures above it. The gap between the two is only
            # worth printing when it is, and the page decides on this flag
            # rather than comparing dates itself.
            "holders_as_at": holders_at.date().isoformat() if holders_at else None,
            "holders_comparable": bool(
                latest
                and holders_at
                and holders_at.date().isoformat() == latest["date"]
            ),
        },
    }


def licence_history_csv(report: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    """The history, one row per day, for the export button."""
    header = [
        "Date",
        "Seats",
        "Assigned",
        "Unassigned",
        "Assigned %",
        "Suspended",
        "Warning",
        "Locked out",
        "Subscriptions",
    ]
    rows = [
        [
            d["date"],
            d["seats"],
            d["assigned"],
            d["unassigned"],
            d["assigned_pct"],
            d["suspended"],
            d["warning"],
            d["locked_out"],
            d["subscriptions"],
        ]
        for d in report["history"]
    ]
    return header, rows


def subscriptions_csv(report: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
    """Each subscription on the latest day in the window."""
    header = ["Subscription", "Subscription ID", "Seats", "Assigned", "Unassigned",
              "Assigned %", "Status"]
    rows = [
        # A status we never recorded says so, the same words the page shows.
        # Left as None it exports as an empty cell, and a blank Status column
        # in a spreadsheet reads as a subscription Microsoft gave no status
        # rather than as a gap in our own history.
        [s["name"], s["sku_id"], s["seats"], s["assigned"], s["unassigned"],
         s["assigned_pct"], s["status"] or UNRECORDED_SUBSCRIPTION]
        for s in report["subscriptions"]
    ]
    return header, rows


__all__ = [
    "DEFAULT_DAYS",
    "UNRECORDED_SUBSCRIPTION",
    "licence_history_csv",
    "licence_report",
    "subscriptions_csv",
]
