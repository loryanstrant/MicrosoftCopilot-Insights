"""What each Cowork task cost, shared out of Microsoft's billing sessions (8c).

Every test here is about the difference between a measurement and an estimate,
and since this product stopped storing Copilot's replies there is no
measurement left to make. A task's end came from the last reply, so a task has
no duration and no execution interval; a billing session therefore cannot be
paired with the one task it overlapped, and the day's credits cannot be weighted
by how long each task worked. A day's credits for one person are shared
**equally** across that person's tasks for that day, and every row says so.

Most of these tests exist to prove the product does not quietly promote that
estimate into something stronger: no row is ever written under one of the two
retired bases, no row ever names the billing session that supposedly paid for
it, and credits no task can carry are reported as a gap rather than spread over
whatever tasks happen to exist. The two retired bases are still exercised here,
because rows written before the change still hold them and the read path has to
recognise one when it sees it.

Offline, like the rest of phase 8: nothing here reaches the network.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select

from shared.db import SessionLocal
from shared.models import (
    Conversation,
    ConversationCost,
    ConversationCredit,
    CreditSession,
    JobRun,
)
from worker import taskcredits
from worker.taskcredits import (
    BASIS_APPORTIONED,
    BASIS_EQUAL,
    BASIS_MATCHED,
    HISTORICAL_BASES,
)

DAY = date(2026, 11, 18)
NOW = datetime(2026, 11, 19, 6, 0, tzinfo=timezone.utc)
UNIT = "copilotCredit"


def _at(hour: int, minute: int = 0, *, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timezone.utc)


def _task(
    session,
    conversation_id: str,
    *,
    user_id: str = "user-1",
    start: datetime,
    end: datetime,
    day: date | None = None,
    is_cowork: bool = True,
) -> None:
    """One Cowork task, seeded the way this product now stores one.

    ``started_at`` and ``last_activity_at`` are the first and last thing the
    *person* typed, which is all that is kept, and ``conversation_date`` is the
    day the task belongs to. Neither ``elapsed_seconds`` nor the task insight's
    ``active_seconds`` is seeded: both were read off Copilot's replies and are
    written as NULL now, so a fixture that filled either in would be handing the
    code under test a duration the product cannot know. Nothing in the credit
    run reads them, and these tests prove the share-out stands up without them.
    """
    session.add(
        Conversation(
            conversation_id=conversation_id,
            user_id=user_id,
            app_class="cowork",
            app_name="Cowork",
            is_cowork=is_cowork,
            started_at=start,
            last_activity_at=end,
            conversation_date=day or start.date(),
            elapsed_seconds=None,
        )
    )


def _session_row(
    session,
    session_id: str,
    *,
    user_id: str = "user-1",
    start: datetime | None,
    end: datetime | None,
    credits: float = 10.0,
    unit: str | None = UNIT,
    day: date = DAY,
    source_session_id: str | None = None,
) -> None:
    """One of Microsoft's billing sessions.

    ``start`` and ``end`` are still seeded because they are Microsoft's own
    record of the bill and are still stored, but nothing reads them any more:
    they were read to find the task a session overlapped, and there is no task
    interval left to overlap with. Several tests below set them deliberately to
    prove that.
    """
    session.add(
        CreditSession(
            session_id=session_id,
            user_id=user_id,
            source_session_id=source_session_id,
            started_at=start,
            ended_at=end,
            consumed_quantity=credits,
            unit=unit,
            usage_date=day,
        )
    )


async def _run(**kwargs: Any) -> dict[str, Any]:
    return await taskcredits.match_task_credits(SessionLocal, now=NOW, **kwargs)


async def _rows(session) -> dict[str, ConversationCredit]:
    return {
        row.conversation_id: row
        for row in (await session.execute(select(ConversationCredit))).scalars()
    }


# --- never matched by time any more ------------------------------------------
async def test_one_session_overlapping_one_task_is_still_only_shared_equally(
    session,
) -> None:
    """The case that used to be a measurement, and is now an estimate.

    One task, one billing session, and the session's window sits inside the
    task's. This is exactly the shape that used to be written as
    ``matched_by_time`` and shown as what Microsoft billed for that task. The
    overlap cannot be established any more — the task's end came from Copilot's
    replies, which are no longer kept — so the figure is the day's pool shared
    equally, which with one task is the whole pool. The amount is the same 12.5;
    what changed is that the row no longer claims to have measured it.
    """
    _task(session, "task-1", start=_at(9), end=_at(10))
    _session_row(session, "bill-1", start=_at(9, 10), end=_at(9, 50), credits=12.5)
    await session.commit()

    stats = await _run()

    rows = await _rows(session)
    assert rows["task-1"].basis == BASIS_EQUAL
    assert rows["task-1"].basis not in HISTORICAL_BASES
    assert rows["task-1"].credits == 12.5
    # No billing session id. Recording one would say "this is the session that
    # paid for this task", which is the one claim that cannot be made.
    assert rows["task-1"].session_id is None
    assert rows["task-1"].unit == UNIT
    assert rows["task-1"].usage_date == DAY
    assert "estimate" in rows["task-1"].note.lower()
    assert stats["tasks_apportioned"] == 1
    assert stats["basis"] == BASIS_EQUAL
    # The keys that counted matches are gone rather than reported as zero: a run
    # that says it matched 0 of 1 reads as a run that tried and failed, and this
    # one did not try.
    assert "sessions_matched" not in stats
    assert "tasks_matched" not in stats


async def test_a_task_from_the_day_before_is_not_given_todays_credits(
    session,
) -> None:
    """Nothing reaches across midnight to find a task any more.

    The task's last prompt is at half past midnight and the billing session is
    reported on the later day, which used to be matched as a pair. Carrying that
    over now would mean asserting the task was still running after midnight, and
    without an end time nobody knows that. So the day's credits are shared with
    the tasks dated that day — here, none — and the credits are reported as
    carried by nothing rather than given to yesterday's task.
    """
    yesterday = DAY - timedelta(days=1)
    _task(
        session,
        "task-late",
        start=_at(23, 30, day=yesterday),
        end=_at(0, 30),
        day=yesterday,
    )
    _session_row(session, "bill-late", start=_at(23, 40, day=yesterday), end=_at(0, 10))
    await session.commit()

    stats = await _run()

    assert await _rows(session) == {}
    assert stats["credits_without_tasks"] == 10.0
    assert stats["tasks_apportioned"] == 0


# --- shared equally, because nothing is known about the sizes ----------------
async def test_a_days_credits_are_split_equally_between_two_tasks(
    session,
) -> None:
    """Two tasks, half each, however long each one looks.

    The share used to be weighted by how long each task worked, read from
    Copilot's replies. With no duration for either task there is nothing to
    weight by, so the 80 credits are halved: 40 and 40 where the weighted split
    was 60 and 20. Saying the two tasks are indistinguishable is the honest
    answer, where a weight derived from prompt timings would dress that
    ignorance up as proportion.
    """
    _task(session, "task-long", start=_at(9), end=_at(11))
    _task(session, "task-short", start=_at(9, 30), end=_at(10))
    _session_row(session, "bill-1", start=_at(9, 40), end=_at(9, 50), credits=80.0)
    await session.commit()

    stats = await _run()

    rows = await _rows(session)
    assert {row.basis for row in rows.values()} == {BASIS_EQUAL}
    assert rows["task-long"].credits == 40.0
    assert rows["task-short"].credits == 40.0
    # Nothing was measured, so no billing session id is claimed for either.
    assert rows["task-long"].session_id is None
    assert rows["task-short"].session_id is None
    assert stats["sessions"] == 1
    assert stats["tasks_apportioned"] == 2


async def test_a_task_with_two_billing_sessions_in_its_day_is_never_called_measured(
    session,
) -> None:
    # Two of the day's billing sessions and one task to carry them. The task
    # gets the whole day's pool because it is the only task, and the row still
    # names neither session: the count is context for the estimate, never a link.
    _task(session, "task-1", start=_at(9), end=_at(12))
    _session_row(session, "bill-1", start=_at(9, 10), end=_at(9, 20), credits=4.0)
    _session_row(session, "bill-2", start=_at(11, 0), end=_at(11, 30), credits=6.0)
    await session.commit()

    await _run()

    rows = await _rows(session)
    assert rows["task-1"].basis == BASIS_EQUAL
    assert rows["task-1"].credits == 10.0
    assert rows["task-1"].sessions == 2
    assert rows["task-1"].session_id is None


async def test_a_task_is_only_given_the_credits_billed_on_its_own_day(session) -> None:
    """A task billed on two days keeps only its own day's share.

    The task's prompts run up to the small hours and Microsoft billed on both
    days. The later day's credits are not added to it: that would assert the
    task was still running after midnight, and the end time that would have
    shown it came from Copilot's replies. So the task carries the 4 credits
    billed on its own day, and the 6 billed on the next day are reported as
    credits no task can carry rather than handed to the nearest candidate.
    """
    yesterday = DAY - timedelta(days=1)
    _task(
        session,
        "task-late",
        start=_at(23, 0, day=yesterday),
        end=_at(1, 0),
        day=yesterday,
    )
    _session_row(
        session,
        "bill-first",
        start=_at(23, 10, day=yesterday),
        end=_at(23, 50, day=yesterday),
        credits=4.0,
        day=yesterday,
    )
    _session_row(session, "bill-second", start=_at(0, 10), end=_at(0, 50), credits=6.0)
    await session.commit()

    stats = await _run()

    row = (await _rows(session))["task-late"]
    assert row.basis == BASIS_EQUAL
    assert row.credits == 4.0
    assert row.usage_date == yesterday
    assert row.sessions == 1
    assert row.session_id is None
    assert "estimate" in row.note.lower()
    assert stats["credits_apportioned"] == 4.0
    assert stats["credits_without_tasks"] == 6.0
    assert stats["days"] == 2


async def test_a_session_with_no_times_still_has_its_credits_shared(
    session,
) -> None:
    """Microsoft's own timestamps being missing changes nothing now.

    This used to be the one session that could not be matched and had to be
    pooled instead. Nothing reads a session's start or end any more, so a
    session with neither is treated exactly like one with both: its credits are
    part of the day's pool and are shared with the day's tasks.
    """
    _task(session, "task-1", start=_at(9), end=_at(10))
    _session_row(session, "bill-blank", start=None, end=None, credits=7.0)
    await session.commit()

    stats = await _run()

    rows = await _rows(session)
    # "We cannot tell which task this paid for" is a different answer from "it
    # paid for nothing", so the credits still land — as an estimate.
    assert rows["task-1"].basis == BASIS_EQUAL
    assert rows["task-1"].credits == 7.0
    assert rows["task-1"].sessions == 1
    assert stats["sessions"] == 1


async def test_neither_of_two_tasks_is_given_a_bigger_share_than_the_other(
    session,
) -> None:
    """The task that looks busier does not get more.

    One task's prompts span an hour and the other's a couple of minutes, which
    is all that is left of the timings that used to decide the weights. They are
    not evidence of how much work either task did, so they buy neither task a
    larger share: the 60 credits are halved. Under the old working-time weights
    this pair came out 57 and 3.
    """
    _task(session, "task-busy", start=_at(9), end=_at(10))
    _task(session, "task-quiet", start=_at(9), end=_at(9, 2))
    _session_row(session, "bill-1", start=_at(9, 10), end=_at(9, 20), credits=60.0)
    await session.commit()

    await _run()

    rows = await _rows(session)
    assert rows["task-busy"].credits == 30.0
    assert rows["task-quiet"].credits == 30.0
    assert {row.basis for row in rows.values()} == {BASIS_EQUAL}


# --- one basis a day, and never one of the retired two (8c.2) ----------------
async def test_every_task_on_a_rebuilt_day_gets_the_same_basis(session) -> None:
    """The two bases used to appear side by side; now neither is written.

    One of these tasks has the shape that used to be matched one-to-one and the
    other two the shape that used to be apportioned by working time. All three
    now come out of the same pool on the same basis, nothing is described as
    what Microsoft billed, and the shares still add back up to the 14 credits
    Microsoft billed for the day.
    """
    _task(session, "task-clean", start=_at(9), end=_at(9, 30))
    _task(session, "task-messy-a", start=_at(14), end=_at(15))
    _task(session, "task-messy-b", start=_at(14, 10), end=_at(14, 50))
    _session_row(session, "bill-clean", start=_at(9, 5), end=_at(9, 20), credits=5.0)
    _session_row(session, "bill-messy", start=_at(14, 20), end=_at(14, 40), credits=9.0)
    await session.commit()

    await _run()

    rows = await _rows(session)
    assert {row.basis for row in rows.values()} == {BASIS_EQUAL}
    assert not {row.basis for row in rows.values()} & set(HISTORICAL_BASES)
    assert round(sum(row.credits for row in rows.values()), 6) == 14.0
    for row in rows.values():
        assert round(row.credits, 6) == round(14.0 / 3, 6)
        # Each row says it is an estimate, and none of them claims the stronger
        # thing the matched rows used to say.
        assert "estimate" in row.note.lower()
        assert "what Microsoft billed" not in row.note


# --- what is never done ------------------------------------------------------
async def test_the_billing_sessions_own_source_id_is_never_joined(session) -> None:
    # ``sourceSessionId`` matched nothing when it was measured against every
    # identifier this product holds. Here it is set to the task's own id — the
    # most tempting possible coincidence. A product that joined on it would
    # write this row as a measurement and name the session on it; this one
    # shares the day's credits equally and names nothing, exactly as it would
    # have if the field were empty.
    _task(session, "task-1", start=_at(9), end=_at(10))
    _session_row(
        session,
        "bill-1",
        start=_at(20),
        end=_at(20, 30),
        credits=3.0,
        source_session_id="task-1",
    )
    await session.commit()

    await _run()

    rows = await _rows(session)
    assert rows["task-1"].basis == BASIS_EQUAL
    assert rows["task-1"].credits == 3.0
    assert rows["task-1"].session_id is None


async def test_a_conversation_that_is_not_a_cowork_task_is_never_given_credits(
    session,
) -> None:
    _task(session, "chat-1", start=_at(9), end=_at(10), is_cowork=False)
    _session_row(session, "bill-1", start=_at(9, 10), end=_at(9, 20), credits=5.0)
    await session.commit()

    stats = await _run()

    assert await _rows(session) == {}
    assert stats["credits_without_tasks"] == 5.0


async def test_credits_with_no_task_to_carry_them_are_reported_not_spread(
    session,
) -> None:
    # Somebody else's task that day, and none of this person's. The credits are
    # real, nothing can carry them, and that is said in the run's figures rather
    # than inflating whatever tasks do exist.
    _task(session, "task-other", user_id="user-2", start=_at(9), end=_at(10))
    _session_row(session, "bill-1", user_id="user-1", start=_at(9), end=_at(10), credits=8.0)
    await session.commit()

    stats = await _run()

    assert await _rows(session) == {}
    assert stats["credits_without_tasks"] == 8.0


async def test_two_units_of_measure_are_never_added_together(session) -> None:
    _task(session, "task-1", start=_at(9), end=_at(12))
    _session_row(session, "bill-credits", start=_at(9, 10), end=_at(9, 20), credits=10.0)
    _session_row(
        session, "bill-other", start=_at(11), end=_at(11, 30), credits=4.0, unit="somethingElse"
    )
    await session.commit()

    await _run()

    row = (await _rows(session))["task-1"]
    assert row.credits == 10.0
    assert row.unit == UNIT
    assert row.partial is True
    # Each unit is pooled and shared on its own, and neither pool makes the row
    # a measurement: being the only session in its unit is not evidence that it
    # paid for this task.
    assert row.basis == BASIS_EQUAL
    assert "more than one unit of measure" in row.note
    assert "somethingElse" in row.note


# --- what is never retired ---------------------------------------------------
async def test_a_day_with_no_sessions_keeps_what_was_already_worked_out(
    session,
) -> None:
    old = DAY - timedelta(days=5)
    # Both of the retired bases, because rows still hold them and the read path
    # has to recognise either one. They are left exactly as recorded, basis
    # included, so the Cost page can label them historical instead of showing
    # them beside today's estimates as though they were worked out the same way.
    session.add(
        ConversationCredit(
            conversation_id="task-old",
            user_id="user-1",
            usage_date=old,
            credits=99.0,
            unit=UNIT,
            basis=BASIS_MATCHED,
            sessions=1,
        )
    )
    session.add(
        ConversationCredit(
            conversation_id="task-older",
            user_id="user-1",
            usage_date=old,
            credits=12.0,
            unit=UNIT,
            basis=BASIS_APPORTIONED,
            sessions=2,
        )
    )
    _task(session, "task-1", start=_at(9), end=_at(10))
    _session_row(session, "bill-1", start=_at(9, 10), end=_at(9, 20), credits=5.0)
    await session.commit()

    await _run()

    rows = await _rows(session)
    # Only the days Microsoft gave sessions for are rebuilt. The older day was
    # not re-read, so it is not thrown away.
    assert rows["task-old"].credits == 99.0
    assert rows["task-old"].basis == BASIS_MATCHED
    assert rows["task-older"].credits == 12.0
    assert rows["task-older"].basis == BASIS_APPORTIONED
    assert {rows["task-old"].basis, rows["task-older"].basis} == set(HISTORICAL_BASES)
    # The day that was rebuilt gets this product's current basis.
    assert rows["task-1"].credits == 5.0
    assert rows["task-1"].basis == BASIS_EQUAL


async def test_no_billing_sessions_at_all_removes_nothing(session) -> None:
    session.add(
        ConversationCredit(
            conversation_id="task-old",
            user_id="user-1",
            usage_date=DAY,
            credits=42.0,
            unit=UNIT,
            basis=BASIS_MATCHED,
            sessions=1,
        )
    )
    await session.commit()

    stats = await _run()

    assert "skipped" in stats
    rows = await _rows(session)
    assert rows["task-old"].credits == 42.0


async def test_the_uploaded_estimate_is_left_exactly_as_it_was(session) -> None:
    # The two figures live in two tables on purpose. Adding a measured figure to
    # a shared-out one produces a number that answers no question.
    session.add(
        ConversationCost(
            conversation_id="task-1",
            user_id="user-1",
            credits=1.0,
            basis="user_share",
            period_start=DAY,
            period_end=DAY,
        )
    )
    _task(session, "task-1", start=_at(9), end=_at(10))
    _session_row(session, "bill-1", start=_at(9, 10), end=_at(9, 20), credits=5.0)
    await session.commit()

    await _run()

    old = (await session.execute(select(ConversationCost))).scalars().one()
    assert old.credits == 1.0
    assert old.basis == "user_share"
    assert (await _rows(session))["task-1"].credits == 5.0


async def test_a_second_run_does_not_double_the_figures(session) -> None:
    _task(session, "task-1", start=_at(9), end=_at(10))
    _session_row(session, "bill-1", start=_at(9, 10), end=_at(9, 20), credits=5.0)
    await session.commit()

    await _run()
    await _run()

    rows = await _rows(session)
    assert len(rows) == 1
    assert rows["task-1"].credits == 5.0


async def test_the_run_appears_in_run_history_with_its_figures(session) -> None:
    _task(session, "task-1", start=_at(9), end=_at(10))
    _session_row(session, "bill-1", start=_at(9, 10), end=_at(9, 20), credits=5.0)
    await session.commit()

    await _run(job_name="scheduled-task-credits")

    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.job_name == "scheduled-task-credits"
    assert job.status == "success"
    assert job.finished_at is not None
    # The run's own figures are the ones the product stands behind: tasks given
    # a share, and the basis they were given it on. Nothing counts matches,
    # because nothing matches.
    assert job.stats["tasks_apportioned"] == 1
    assert job.stats["credits_apportioned"] == 5.0
    assert job.stats["basis"] == BASIS_EQUAL
    assert "tasks_matched" not in job.stats
    assert job.stats["days"] == 1
    assert job.stats["people"] == 1


async def test_a_failure_is_recorded_as_a_failure(session, monkeypatch) -> None:
    _task(session, "task-1", start=_at(9), end=_at(10))
    _session_row(session, "bill-1", start=_at(9, 10), end=_at(9, 20), credits=5.0)
    await session.commit()

    def _boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the database went away")

    # ``_pairings`` went with the time-based matching, so the failure is injected
    # into the share-out that replaced it.
    monkeypatch.setattr(taskcredits, "_apportion_one", _boom)
    assert await taskcredits.match_task_credits_quietly(SessionLocal) is None

    job = (await session.execute(select(JobRun))).scalars().one()
    assert job.status == "failed"
    # Recorded as a label, never as the exception's message. This lands in
    # ``job_runs.stats`` and is read back in Run history, and a database error's
    # representation carries the failed statement's bound parameters — on this
    # path, the tasks and sessions of a real person
    # (``docs/specs/prompts-only-retention.md``).
    assert job.stats["error"] == "RuntimeError"
    # …and the message is nowhere else on the run either.
    assert "the database went away" not in str(job.stats)
