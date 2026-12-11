"""Copilot Credits read from Graph: what gets stored, and what must never be.

Offline. The fake below answers with the shapes a real tenant returned on
17 November 2026 — recorded in ``docs/sources/evidence/`` and contracted in
``docs/sources/copilot-credits.md`` — so the mapping is tested without a tenant
and no test here reaches the network.

Three of these tests exist to stop arithmetic that looks obviously right and is
wrong: a remaining figure computed as purchased minus consumed, a tenant total
summed from per-group rows, and an empty answer stored as a zero.
"""
from __future__ import annotations

import inspect
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from api import metrics
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    CreditBalance,
    CreditDayStatus,
    CreditFundingMonth,
    CreditGroupDay,
    CreditServiceDay,
    CreditSession,
    CreditUserDay,
    CreditUserService,
    IngestState,
    JobRun,
)
from worker import credits
from worker.graph import GraphError

# Mid-morning on 4 November, so the trailing week spans two months: 1–3 November
# and 28–31 October. That exercises the funding read's month list and the detail
# window's month-end rule in the same run.
NOW = datetime(2026, 11, 4, 9, 30, tzinfo=timezone.utc)
WINDOW = [date(2026, 11, 3) - timedelta(days=i) for i in range(7)]

BALANCE = [
    {
        "billingMethod": "prepaidCredits",
        "purchasedQuantity": 1000.0,
        "consumedQuantity": 600.0,
        # Deliberately not 400: Microsoft calculates this and documents that it
        # is not purchased minus consumed, so a product that derived it would
        # show 400 here and be caught by the test below.
        "remainingQuantity": 380.0,
        "unit": "copilotCredit",
        "dataStatus": {"lastModifiedDateTime": "2026-11-04T07:00:00Z"},
    },
    {
        # Pay-as-you-go has a consumed figure and nothing else. Absent is not
        # zero: "nothing left" and "the question doesn't apply" are different.
        "billingMethod": "payAsYouGo",
        "consumedQuantity": 25.0,
        "unit": "copilotCredit",
    },
]
FUNDING = [
    {"id": "prepaid", "fundingClass": "prepaid", "consumedQuantity": 600.0, "unit": "copilotCredit",
     "dataStatus": {"latestSourceDateTime": "2026-11-04T07:00:00Z"}},
    {"id": "payAsYouGo", "fundingClass": "payAsYouGo", "consumedQuantity": 25.0, "unit": "copilotCredit"},
    # Overage exists here and nowhere else: the daily reports exclude it.
    {"id": "overage", "fundingClass": "overage", "consumedQuantity": 12.0, "unit": "copilotCredit"},
    {"id": "nonBillable", "fundingClass": "nonBillable", "consumedQuantity": 3.0, "unit": "copilotCredit"},
]
PEOPLE = {"alice": 4.0, "bob": 2.0}


def _unavailable() -> GraphError:
    return GraphError("Graph 404: no usage", status_code=404, code="usageDataUnavailable")


class FakeCredits:
    """Microsoft's recorded answers, with every call written down."""

    def __init__(
        self,
        *,
        unit: str = "copilotCredit",
        fail: set[str] | None = None,
        no_data: set[str] | None = None,
        service_quantity: float = 6.0,
    ) -> None:
        self.unit = unit
        self.fail = fail or set()
        self.no_data = no_data or set()
        self.service_quantity = service_quantity
        self.calls: list[tuple[str, str]] = []

    def _check(self, report: str, key: str) -> None:
        self.calls.append((report, key))
        if report in self.fail:
            raise GraphError("Graph 403: forbidden", status_code=403, code="forbidden")
        if report in self.no_data:
            raise _unavailable()

    async def get_tenant_credit_balance(self) -> list[dict]:
        self._check("balance", "-")
        return [dict(row, unit=self.unit) for row in BALANCE]

    async def get_funding_usage(self, month: str) -> list[dict]:
        self._check("funding", month)
        return [dict(row, unit=self.unit) for row in FUNDING]

    async def iter_service_usage(self, day, **_kw):
        self._check("service", day.isoformat())
        yield {"serviceId": "cowork", "consumedQuantity": self.service_quantity, "unit": self.unit}

    async def iter_user_usage(self, day, **_kw):
        self._check("user", day.isoformat())
        for user_id, quantity in PEOPLE.items():
            yield {"userId": user_id, "consumedQuantity": quantity, "unit": self.unit, "sessionCount": 2}

    async def iter_group_usage(self, day, **_kw):
        self._check("group", day.isoformat())
        # Two policy groups whose figures add up to more than the day's service
        # total, because a person in both is counted in both.
        for group_id, quantity in (("policy-a", 5.0), ("policy-b", 4.0)):
            yield {"groupId": group_id, "consumedQuantity": quantity, "unit": self.unit, "sessionCount": 1}

    async def get_user_usage_detail(self, user_id, start, end) -> dict:
        self._check("detail", f"{user_id}:{start.isoformat()}")
        return {
            "userId": user_id,
            "consumedQuantity": PEOPLE[user_id],
            "unit": self.unit,
            "sessionCount": 1,
            "dataStatus": {"latestSourceDateTime": "2026-11-04T07:00:00Z"},
        }

    async def iter_user_detail_services(self, user_id, start, end):
        self._check("detail_services", f"{user_id}:{start.date().isoformat()}")
        # ``id``, not ``serviceId`` — the detail report names it differently.
        yield {"id": "cowork", "consumedQuantity": PEOPLE[user_id], "unit": self.unit}

    async def iter_user_detail_sessions(self, user_id, start, end):
        self._check("detail_sessions", f"{user_id}:{start.date().isoformat()}")
        yield {
            "id": f"{user_id}-{start.date().isoformat()}",
            "sourceSessionId": "8f1c0e2a-0000-4000-8000-000000000001",
            "consumedQuantity": PEOPLE[user_id],
            "unit": self.unit,
            "firstActivityDateTime": f"{start.date().isoformat()}T01:05:00Z",
            "lastActivityDateTime": f"{start.date().isoformat()}T01:19:00Z",
        }

    async def aclose(self) -> None:
        pass


async def _configured(session) -> None:
    session.add(
        AppConfig(id=1, tenant_id="tenant", client_id="client", client_secret_encrypted="encrypted")
    )
    await session.commit()


async def _run(client: FakeCredits, *, now: datetime = NOW, **kwargs) -> dict:
    return await credits.collect_credits(SessionLocal, client=client, now=now, **kwargs)


async def _count(session, model) -> int:
    return await session.scalar(select(func.count()).select_from(model))


def _utc(value: datetime | None) -> datetime | None:
    """SQLite hands timestamps back without a zone; Postgres keeps it."""
    if value is None or value.tzinfo is not None:
        return value
    return value.replace(tzinfo=timezone.utc)


async def _run_rows(session) -> list[dict]:
    """What Run history would put on the screen for the runs so far."""
    session.expire_all()
    return await metrics.run_history(session)


# --- one run, everything stored -------------------------------------------------
async def test_a_run_stores_every_report_it_can_read(session):
    await _configured(session)
    fake = FakeCredits()
    stats = await _run(fake)

    assert stats["balance_rows"] == 2
    # Two months are touched by a seven-day window ending 3 November.
    assert stats["funding_rows"] == 8
    assert stats["service_rows"] == 7
    assert stats["user_rows"] == 14
    assert stats["group_rows"] == 14
    assert stats["detail_people"] == 14 and stats["detail_people_skipped"] == 0
    # Rows written, not calls answered: fourteen people-days each brought one
    # service row and one session row.
    assert stats["detail_services"] == 14 and stats["detail_sessions"] == 14
    assert "errors" not in stats

    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "success" and job.stats["full_sweep"] is True

    prepaid = await session.get(CreditBalance, "prepaidCredits")
    # Microsoft's own figure, never purchased minus consumed (which is 400).
    assert prepaid.remaining_quantity == 380.0
    assert _utc(prepaid.provider_as_of) == datetime(2026, 11, 4, 7, 0, tzinfo=timezone.utc)
    paygo = await session.get(CreditBalance, "payAsYouGo")
    assert paygo.purchased_quantity is None and paygo.remaining_quantity is None

    # The provider's strings are the keys, stored exactly as returned.
    months = {
        (r.period_month, r.funding_class): r.consumed_quantity
        for r in (await session.execute(select(CreditFundingMonth))).scalars()
    }
    assert months[("2026-11", "overage")] == 12.0
    assert months[("2026-10", "nonBillable")] == 3.0

    sessions = (await session.execute(select(CreditSession))).scalars().all()
    assert len(sessions) == 14
    one = next(s for s in sessions if s.user_id == "alice" and s.usage_date == date(2026, 11, 3))
    assert _utc(one.started_at) == datetime(2026, 11, 3, 1, 5, tzinfo=timezone.utc)
    assert _utc(one.ended_at) == datetime(2026, 11, 3, 1, 19, tzinfo=timezone.utc)
    # Stored, because it came back; never used as a key.
    assert one.source_session_id == "8f1c0e2a-0000-4000-8000-000000000001"
    assert await _count(session, CreditUserService) == 14

    # Every report/day read is accounted for, including the detail.
    reports = {
        r: c
        for r, c in (
            await session.execute(
                select(CreditDayStatus.report, func.count()).group_by(CreditDayStatus.report)
            )
        ).all()
    }
    assert reports == {"funding": 2, "service": 7, "user": 7, "group": 7, "user_detail": 7}
    assert all(
        row.complete and not row.data_unavailable
        for row in (await session.execute(select(CreditDayStatus))).scalars()
        if row.report != "user_detail"
    )


async def test_only_completed_days_are_read(session):
    await _configured(session)
    fake = FakeCredits()
    await _run(fake)
    days = sorted({day for report, day in fake.calls if report == "user"})
    assert days == sorted(d.isoformat() for d in WINDOW)
    # Today is never asked for: the API refuses it, and a part-day figure stored
    # as a day's total would be wrong twice over.
    assert NOW.date().isoformat() not in days


# --- an empty answer is not a zero ---------------------------------------------
async def test_no_usage_data_is_recorded_as_no_data_and_never_as_zero(session):
    await _configured(session)
    stats = await _run(FakeCredits(no_data={"service", "funding"}))
    # Nothing invented: no rows at all, rather than rows reading zero.
    assert await _count(session, CreditServiceDay) == 0
    assert await _count(session, CreditFundingMonth) == 0
    rows = (
        await session.execute(select(CreditDayStatus).where(CreditDayStatus.report == "service"))
    ).scalars().all()
    assert len(rows) == 7
    assert all(r.data_unavailable and not r.complete and r.error is None for r in rows)
    # "The source reported no usage" is not a failure of ours.
    assert "errors" not in stats
    assert (await session.execute(select(JobRun))).scalars().one().status == "success"
    assert stats["no_data_days"] == 9


async def test_an_empty_page_is_a_zero_because_the_read_finished(session):
    await _configured(session)

    class NoRows(FakeCredits):
        async def iter_service_usage(self, day, **_kw):
            self._check("service", day.isoformat())
            return
            yield  # pragma: no cover - makes this an async generator

    await _run(NoRows())
    rows = (
        await session.execute(select(CreditDayStatus).where(CreditDayStatus.report == "service"))
    ).scalars().all()
    # Complete, no rows, no data_unavailable: that day really was zero, and a
    # page can say so.
    assert all(r.complete and r.rows == 0 and not r.data_unavailable for r in rows)


# --- failures ------------------------------------------------------------------
async def test_a_failed_read_leaves_the_other_figures_and_is_only_partly_done(session):
    await _configured(session)
    await _run(FakeCredits())
    before = (await session.get(CreditBalance, "prepaidCredits")).fetched_at
    # Let go of the read transaction before the next run writes.
    await session.commit()

    later = NOW + timedelta(hours=1)
    stats = await _run(FakeCredits(fail={"balance"}), now=later)
    assert stats["errors"] and stats["errors"][0].startswith("getTenantCreditBalance: 403 forbidden")
    jobs = (await session.execute(select(JobRun).order_by(JobRun.id))).scalars().all()
    # ``partial``, not ``failed``: the funding, daily and detail reads all stored
    # rows in this same run, and the assertion below proves it. Calling the run
    # Failed would send somebody hunting for figures that are on the screen.
    assert [j.status for j in jobs] == ["success", "partial"]
    assert jobs[1].stats["error"].startswith("getTenantCreditBalance")

    # Yesterday's balance is still there, with its own age, and the funding read
    # that succeeded in the same run was stored.
    await session.commit()
    prepaid = await session.get(CreditBalance, "prepaidCredits")
    await session.refresh(prepaid)
    assert prepaid.remaining_quantity == 380.0 and prepaid.fetched_at == before
    assert await _count(session, CreditFundingMonth) == 8


# --- the three things a run can be called -------------------------------------
# Three outcomes, driven all the way through to what Run history puts on screen,
# the same way ``tests/test_costs.py`` holds the Azure cost collector to it.
async def test_run_history_says_succeeded_when_nothing_was_refused(session):
    await _configured(session)
    await _run(FakeCredits())

    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "success"
    rows = await _run_rows(session)
    assert [r["state"] for r in rows] == ["succeeded"]
    assert rows[0]["error"] is None


async def test_run_history_says_partly_done_when_one_report_was_refused(session):
    await _configured(session)
    stats = await _run(FakeCredits(fail={"balance"}))

    # Nothing came back for the balance; eight months of funding and a week of
    # daily figures did. That is a partial run, and the row says so.
    assert stats["balance_rows"] == 0
    assert stats["funding_rows"] == 8 and stats["user_rows"] == 14
    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "partial"
    assert job.stats["errors"][0].startswith("getTenantCreditBalance: 403")
    assert job.finished_at is not None
    rows = await _run_rows(session)
    assert rows[0]["state"] == "partial"
    assert rows[0]["error"].startswith("getTenantCreditBalance")


async def test_run_history_says_failed_when_not_one_report_came_back(session):
    await _configured(session)
    stats = await _run(FakeCredits(fail={"balance", "funding", "service", "user", "group"}))

    # Every read refused, so not one of the stored-row counters moved — and with
    # no daily figures stored there is nobody to read the per-person detail for.
    assert [stats[key] for key in credits._STORED_COUNTERS] == [0] * 7
    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "failed"
    rows = await _run_rows(session)
    assert rows[0]["state"] == "failed"


async def test_a_no_usage_day_is_never_what_makes_a_run_partial(session):
    await _configured(session)
    # A 404 usageDataUnavailable is Microsoft saying there was no usage, so it
    # never reaches the three-outcome rule at all: the run is a plain success.
    # ``no_data_days`` is deliberately left out of ``_STORED_COUNTERS`` for the
    # same reason.
    stats = await _run(FakeCredits(no_data={"service", "funding"}))
    assert stats["no_data_days"] == 9 and "errors" not in stats
    assert credits._run_status(stats, []) == "success"
    assert "no_data_days" not in credits._STORED_COUNTERS
    rows = await _run_rows(session)
    assert rows[0]["state"] == "succeeded"


async def test_a_detail_read_that_stored_nothing_is_not_partly_done(session):
    await _configured(session)
    # Yesterday's run worked, so there are people-days on file to read detail
    # for. This run is refused everything except the root detail call — which is
    # answered, and counted, and then followed by a breakdown read that is
    # refused, so not one row is written.
    await _run(FakeCredits())
    await session.commit()
    later = NOW + timedelta(hours=1)
    stats = await _run(
        FakeCredits(fail={"balance", "funding", "service", "user", "group", "detail_services"}),
        now=later,
    )

    # ``detail_people`` moved and is deliberately not what decides this.
    assert stats["detail_people"] == 14
    assert [stats[key] for key in credits._STORED_COUNTERS] == [0] * 7
    assert "detail_people" not in credits._STORED_COUNTERS
    jobs = (await session.execute(select(JobRun).order_by(JobRun.id))).scalars().all()
    assert [j.status for j in jobs] == ["success", "failed"]
    # Looked up by run rather than by position: both runs start inside the same
    # second here, so which one Run history lists first is not decided.
    history = {row["id"]: row["state"] for row in await _run_rows(session)}
    assert history[jobs[0].id] == "succeeded" and history[jobs[1].id] == "failed"
    # Yesterday's detail is untouched: a failed read never retires what was
    # stored before it.
    assert await _count(session, CreditUserService) == 14


async def test_an_unexpected_unit_marks_the_row_partial(session):
    await _configured(session)
    await _run(FakeCredits(unit="widget"))
    row = (await session.execute(select(CreditServiceDay))).scalars().first()
    assert row.partial and row.unit == "widget" and "copilotCredit" in row.note
    # Stored verbatim, not mapped onto a string the product recognises.
    assert (await session.get(CreditBalance, "prepaidCredits")).unit == "widget"


# --- the arithmetic that must not happen ----------------------------------------
async def test_group_figures_are_stored_and_never_summed(session):
    await _configured(session)
    await _run(FakeCredits())
    day = date(2026, 11, 3)
    groups = await session.scalar(
        select(func.sum(CreditGroupDay.consumed_quantity)).where(CreditGroupDay.usage_date == day)
    )
    service = await session.scalar(
        select(func.sum(CreditServiceDay.consumed_quantity)).where(CreditServiceDay.usage_date == day)
    )
    # 9 against 6: the groups overlap, so their sum is not a tenant total. The
    # collector stores both and derives nothing from the groups.
    assert groups == 9.0 and service == 6.0
    source = inspect.getsource(credits)
    assert "CreditGroupDay" in source
    assert "func.sum(CreditGroupDay" not in source and "sum(CreditGroupDay" not in source


async def test_overage_comes_only_from_the_funding_report(session):
    await _configured(session)
    await _run(FakeCredits())
    classes = set(
        (await session.execute(select(CreditFundingMonth.funding_class))).scalars().all()
    )
    assert "overage" in classes
    # The daily reports carry no funding class at all, so there is nowhere else
    # it could have come from — and the daily totals exclude it by the provider's
    # own account.
    assert not hasattr(CreditServiceDay, "funding_class")
    assert not hasattr(CreditUserDay, "funding_class")


# --- re-reading ------------------------------------------------------------------
async def test_the_week_is_re_read_once_a_day_and_a_new_day_every_run(session):
    await _configured(session)
    await _run(FakeCredits())

    soon = FakeCredits()
    await _run(soon, now=NOW + timedelta(hours=2))
    # Nothing is re-read within the day: every day in the window is already
    # recorded complete. The balance and funding are read every run — they are
    # not per-day figures and the balance has its own watermark.
    assert [c for c in soon.calls if c[0] in ("service", "user", "group")] == []
    assert ("balance", "-") in soon.calls

    # A day later: the newly completed day, and the whole week again.
    next_day = FakeCredits()
    await _run(next_day, now=NOW + timedelta(days=1))
    read = sorted({day for report, day in next_day.calls if report == "user"})
    assert "2026-11-04" in read and len(read) == 7
    state = await session.get(IngestState, "credits:resweep")
    assert state.watermark is not None


async def test_a_day_that_failed_is_retried_on_the_next_run(session):
    await _configured(session)
    await _run(FakeCredits(fail={"user"}))
    assert await _count(session, CreditUserDay) == 0

    retry = FakeCredits()
    await _run(retry, now=NOW + timedelta(hours=1))
    # The failed report's days come back; the ones that succeeded do not.
    assert len({day for report, day in retry.calls if report == "user"}) == 7
    assert [c for c in retry.calls if c[0] == "service"] == []
    assert await _count(session, CreditUserDay) == 14


async def test_a_revision_replaces_the_earlier_figure(session):
    await _configured(session)
    await _run(FakeCredits(service_quantity=6.0))
    # Microsoft sometimes revises a completed day downwards. The later reading
    # wins, and its fetch time says when it arrived.
    await _run(FakeCredits(service_quantity=4.5), now=NOW + timedelta(days=1))
    rows = (
        await session.execute(
            select(CreditServiceDay).where(CreditServiceDay.usage_date == date(2026, 11, 3))
        )
    ).scalars().all()
    assert len(rows) == 1 and rows[0].consumed_quantity == 4.5


# --- the per-person detail is bounded --------------------------------------------
async def test_the_detail_read_is_bounded_and_says_who_it_missed(session):
    await _configured(session)
    fake = FakeCredits()
    stats = await _run(fake, detail_cap=3)
    assert stats["detail_people"] == 3
    # 14 people-days were eligible; 11 were not reached, and the run says so
    # rather than leaving a silent gap.
    assert stats["detail_people_skipped"] == 11
    assert await _count(session, CreditSession) == 3
    # Newest day first, biggest spender first.
    read = [key for report, key in fake.calls if report == "detail_services"]
    assert read[0].endswith("2026-11-03") and read[0].startswith("alice")
    state = await session.get(IngestState, "credits:user_detail")
    assert state.detail == {"people": 3, "not_reached": 11}


async def test_a_month_end_caveat_is_a_note_and_not_an_error(session):
    await _configured(session)
    await _run(FakeCredits())
    rows = {
        row.usage_date: row
        for row in (
            await session.execute(
                select(CreditDayStatus).where(CreditDayStatus.report == "user_detail")
            )
        ).scalars()
    }
    month_end = rows[date(2026, 10, 31)]
    # The read finished. Giving up the last second of the month is worth saying
    # and is not a failure, so it is a note — an error would make a good read
    # look like a bad one everywhere it is shown.
    assert month_end.complete and month_end.error is None
    assert month_end.note and "UTC month" in month_end.note
    assert rows[date(2026, 11, 3)].note is None


async def test_between_sweeps_the_detail_reaches_people_it_missed(session):
    await _configured(session)
    first = FakeCredits()
    await _run(first, detail_cap=3)
    second = FakeCredits()
    await _run(second, now=NOW + timedelta(hours=2), detail_cap=3)

    read_first = [key for report, key in first.calls if report == "detail_services"]
    read_second = [key for report, key in second.calls if report == "detail_services"]
    assert len(read_second) == 3
    # The next hour works through the backlog instead of re-reading the same
    # three biggest spenders for ever.
    assert not set(read_first) & set(read_second)


async def test_the_detail_read_can_be_switched_off_and_still_says_what_it_skipped(session):
    await _configured(session)
    fake = FakeCredits()
    stats = await _run(fake, detail_cap=0)
    assert stats["detail_people"] == 0
    # "None of 14", not "nothing to do".
    assert stats["detail_people_skipped"] == 14
    assert [c for c in fake.calls if c[0].startswith("detail")] == []


async def test_a_person_with_no_detail_for_that_day_is_not_a_failure(session):
    await _configured(session)
    stats = await _run(FakeCredits(no_data={"detail"}))
    assert stats["detail_people"] == 0 and "errors" not in stats
    assert await _count(session, CreditSession) == 0
    assert (await session.execute(select(JobRun))).scalars().one().status == "success"


def test_a_month_end_detail_window_stops_before_midnight():
    start, end, caveat = credits._detail_window(date(2026, 10, 31))
    assert start == datetime(2026, 10, 31, 0, 0, tzinfo=timezone.utc)
    # A detail window crossing a UTC month is refused, so the last second of the
    # month is given up — and said out loud rather than dropped quietly.
    assert end == datetime(2026, 10, 31, 23, 59, 59, tzinfo=timezone.utc)
    assert caveat and "UTC month" in caveat
    start, end, caveat = credits._detail_window(date(2026, 11, 3))
    assert end == datetime(2026, 11, 4, 0, 0, tzinfo=timezone.utc) and caveat is None


# --- configuration and never failing the caller -----------------------------------
async def test_nothing_is_collected_without_credentials(session):
    session.add(AppConfig(id=1))
    await session.commit()
    stats = await _run(FakeCredits())
    assert stats == {"skipped": "Graph credentials are not configured."}
    assert await _count(session, JobRun) == 0


async def test_the_quiet_wrapper_never_raises(session):
    await _configured(session)

    def boom(*_a, **_kw):
        raise RuntimeError("Graph is down")

    original = credits.build_credits_client
    credits.build_credits_client = boom  # type: ignore[assignment]
    try:
        assert await credits.collect_credits_quietly(SessionLocal) is None
    finally:
        credits.build_credits_client = original  # type: ignore[assignment]
    # The run that failed is still in Run history, marked failed.
    job = (await session.execute(select(JobRun))).scalars().one()
    # Recorded as the failure's label, never the exception's message
    # (``docs/specs/prompts-only-retention.md``).
    assert job.status == "failed" and job.stats["error"] == "RuntimeError"
