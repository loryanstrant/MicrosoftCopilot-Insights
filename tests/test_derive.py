"""The deterministic schedule and wastage analysis (worker.derive)."""
from __future__ import annotations

import tracemalloc
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import select

from api import metrics
from api.auth import create_access_token
from api.metrics import TaskFilter
from shared.copilot_apps import COWORK_APP_CLASS, COWORK_CONVERSATION_TYPE, app_class
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    EntraUser,
    Finding,
    Message,
    Schedule,
    Conversation,
    ConversationApproval,
    ConversationAudit,
    ConversationInsight,
)
from worker.derive import (
    Rules,
    cadence,
    derive_all,
    fingerprint,
    is_off_hours,
    mentioned_times,
)
from worker.conversations import rebuild_conversations

SYD = ZoneInfo("Australia/Sydney")
NOW = datetime(2026, 10, 13, 4, 0, tzinfo=timezone.utc)


# --- pure helpers ---------------------------------------------------------------
def test_fingerprint_ignores_case_and_spacing():
    assert fingerprint("Summarise  my\nInbox") == fingerprint("summarise my inbox")
    assert fingerprint("") is None


def test_the_two_helpers_that_read_copilots_answer_are_gone():
    """``says_nothing_found`` and ``split_time`` are not importable any more.

    Both read what Copilot replied — one decided from the final answer that a
    run had found nothing, the other split a task's elapsed time using the gaps
    between Cowork's own progress replies — and no reply is stored
    (``docs/specs/prompts-only-retention.md``). They are deleted rather than
    left returning a default, because a default here is the fabricated zero the
    retention decision ruled out, so this pins their absence: a helper quietly
    reinstated with a stub would start writing those zeros again.
    """
    import worker.derive as derive

    assert not hasattr(derive, "says_nothing_found")
    assert not hasattr(derive, "split_time")


def test_off_hours_uses_the_configured_zone():
    rules = Rules(tz=SYD)
    assert is_off_hours(datetime(2026, 10, 13, 22, 0, tzinfo=SYD), rules)  # 10pm
    assert not is_off_hours(datetime(2026, 10, 13, 10, 0, tzinfo=SYD), rules)
    assert is_off_hours(datetime(2026, 10, 11, 10, 0, tzinfo=SYD), rules)  # Sunday


def test_off_hours_honours_a_half_hour_start_and_end():
    """A day of 08:30 to 17:30 has to mean exactly that.

    While the bounds were integers this comparison read ``local.hour`` alone,
    so 8.5 behaved as 8 and the half hour from 08:00 counted as working time
    nobody had asked for.
    """
    rules = Rules(tz=SYD, work_start=8.5, work_end=17.5)
    assert is_off_hours(datetime(2026, 10, 13, 8, 0, tzinfo=SYD), rules)
    assert is_off_hours(datetime(2026, 10, 13, 8, 29, tzinfo=SYD), rules)
    assert not is_off_hours(datetime(2026, 10, 13, 8, 30, tzinfo=SYD), rules)
    assert not is_off_hours(datetime(2026, 10, 13, 17, 29, tzinfo=SYD), rules)
    assert is_off_hours(datetime(2026, 10, 13, 17, 30, tzinfo=SYD), rules)
    assert is_off_hours(datetime(2026, 10, 13, 18, 0, tzinfo=SYD), rules)


def test_off_hours_still_draws_whole_hours_where_it_always_did():
    """The minutes now count, which must not move an existing whole-hour day."""
    rules = Rules(tz=SYD, work_start=9, work_end=17)
    assert is_off_hours(datetime(2026, 10, 13, 8, 59, tzinfo=SYD), rules)
    assert not is_off_hours(datetime(2026, 10, 13, 9, 0, tzinfo=SYD), rules)
    assert not is_off_hours(datetime(2026, 10, 13, 16, 59, tzinfo=SYD), rules)
    assert is_off_hours(datetime(2026, 10, 13, 17, 0, tzinfo=SYD), rules)


def _hours(start: datetime, n: int, step: timedelta) -> list[datetime]:
    return [start + i * step for i in range(n)]


def test_cadence_hourly_around_the_clock():
    c = cadence(_hours(datetime(2026, 10, 6, 0, 35, tzinfo=timezone.utc), 40, timedelta(hours=1)), SYD)
    assert (c.kind, c.label, c.regular) == ("hourly", "Every hour", True)


def test_cadence_weekdays_at_a_local_time_across_daylight_saving():
    # 4:31pm Sydney on weekdays either side of the 4 October 2026 change.
    days = [date(2026, 10, d) for d in (1, 2, 5, 6, 7, 8, 9, 12)]
    times = [datetime(d.year, d.month, d.day, 16, 31, tzinfo=SYD) for d in days]
    c = cadence(times, SYD)
    assert (c.kind, c.regular) == ("weekdays", True)
    assert c.label == "Weekdays at 16:31"


def test_cadence_weekdays_seen_from_another_time_zone():
    # Weekdays at 9am Sydney are Sunday to Thursday in UTC.
    days = [date(2026, 10, d) for d in (5, 6, 7, 8, 9, 12, 13, 14)]
    times = [datetime(d.year, d.month, d.day, 9, 0, tzinfo=SYD) for d in days]
    c = cadence(times, ZoneInfo("UTC"))
    assert (c.kind, c.regular) == ("weekdays", True)
    assert c.label.startswith("5 days a week at")


def test_cadence_weekly_at_a_utc_time_across_daylight_saving():
    # Set up "every Friday at 02:00 UTC": an hour apart locally after the change.
    times = [datetime(2026, 10, 2, 2, 1, tzinfo=timezone.utc), datetime(2026, 10, 9, 2, 1, tzinfo=timezone.utc)]
    c = cadence(times, SYD)
    assert (c.kind, c.regular) == ("weekly", True)
    assert c.label == "Fridays at 02:01 UTC"


def test_cadence_survives_a_daylight_saving_step_in_the_wrong_zone():
    # Weekdays at 9am Sydney, read with the zone left at UTC: 23:00 then 22:00.
    days = [date(2026, 9, d) for d in (28, 29, 30)] + [date(2026, 10, d) for d in (1, 2, 5, 6, 7, 8)]
    times = [datetime(d.year, d.month, d.day, 9, 0, tzinfo=SYD) for d in days]
    assert cadence(times, ZoneInfo("UTC")).regular is True


def test_cadence_survives_a_daylight_saving_step_right_at_the_edge():
    """The clocks can change after the first kept run, or before the last.

    Mondays at 7:30am Sydney, read with the zone left at UTC, with the kept
    history starting the week before the 4 October 2026 change: 21:30, then
    20:30 for every week after. Looking for the step only where two runs sat on
    each side of it read this as irregular, which cost the schedule its setup
    task on the Schedules page and made the demo's own figures depend on which
    day it was seeded.
    """
    mondays = [date(2026, 9, 28)] + [date(2026, 10, d) for d in (5, 12, 19, 26)]
    mondays += [date(2026, 11, d) for d in (2, 9, 16, 23)]
    times = [datetime(d.year, d.month, d.day, 7, 30, tzinfo=SYD) for d in mondays]
    assert cadence(times, ZoneInfo("UTC")).regular is True
    # And the mirror image: the change lands before the last run.
    earlier = [date(2026, 9, d) for d in (7, 14, 21, 28)] + [date(2026, 10, 5)]
    times = [datetime(d.year, d.month, d.day, 7, 30, tzinfo=SYD) for d in earlier]
    assert cadence(times, ZoneInfo("UTC")).regular is True


def test_cadence_irregular_repeats_are_not_schedules():
    times = [datetime(2026, 10, 1, 9, tzinfo=SYD), datetime(2026, 10, 3, 15, tzinfo=SYD),
             datetime(2026, 10, 9, 11, tzinfo=SYD)]
    assert cadence(times, SYD).regular is False


def test_mentioned_times():
    assert mentioned_times("Every Monday at 7:30am, review…") == [450]
    assert mentioned_times("send it at 4:30pm every weekday") == [990]
    assert mentioned_times("Every Friday at 02:00 UTC") == [120]
    assert mentioned_times("no times here") == []


# --- the whole-history pass ---------------------------------------------------------
HOURLY = "Summarize emails received in my inbox during the previous hour."
WEEKDAY = "Review files accessible to Alice created today and email a summary."


async def _task(s, tid, user, start, prompt, *, extra=()):
    """One Cowork task: its brief, and any later prompts the person typed.

    There is no ``answer`` argument any more and no ``kind="response"`` row.
    Only prompts are stored (``docs/specs/prompts-only-retention.md``), and the
    schema refuses anything else — ``ck_messages_prompt_only``. ``extra`` is
    still ``(gap, text)`` pairs for a follow-up the person typed themselves.
    """
    # SQLite keeps an aware datetime's wall-clock value and drops the zone;
    # store UTC so it reads back as the same instant (Postgres does this itself).
    start = start.astimezone(timezone.utc)
    rows = [{"conversation_id": tid, "message_id": f"{tid}-p", "user_id": user, "kind": "prompt",
             "created_at": start, "text": prompt, "text_length": len(prompt),
             "word_count": len(prompt.split())}]
    clock = start
    for i, (gap, text) in enumerate(extra):
        clock += gap
        rows.append({"conversation_id": tid, "message_id": f"{tid}-x{i}", "user_id": user, "kind": "prompt",
                     "created_at": clock, "text": text, "text_length": len(text or ""),
                     "word_count": len((text or "").split())})
    # Collection stamps every message with the app it came from, and the
    # schedule and wastage rules only read Cowork conversations, so these
    # fixtures carry the same stamp a real Cowork task would.
    for r in rows:
        r["app_class"] = COWORK_APP_CLASS
        r["conversation_type"] = COWORK_CONVERSATION_TYPE
    s.add_all(Message(**r) for r in rows)
    await s.flush()
    await rebuild_conversations(s, [tid])


async def _seed(s):
    s.add(AppConfig(id=1, time_zone="Australia/Sydney"))
    s.add_all([EntraUser(user_id="alice", display_name="Alice", department="Finance"),
               EntraUser(user_id="bob", display_name="Bob", department="Legal")])
    # Bob sets up an hourly schedule…
    setup_at = datetime(2026, 10, 6, 0, 0, tzinfo=timezone.utc)
    await _task(s, "setup", "bob", setup_at, "Every hour, summarise my new emails.")
    s.add(ConversationAudit(conversation_id="setup", records=1, set_up_schedule=True))
    # …which then runs 30 times around the clock. What each run came back with
    # is not seeded, because it is not stored: these runs are recognised as a
    # schedule from their repeated brief and their timestamps alone.
    for i in range(30):
        start = datetime(2026, 10, 6, 0, 35, tzinfo=timezone.utc) + timedelta(hours=i)
        await _task(s, f"h{i}", "bob", start, HOURLY)
    # Alice runs a weekday schedule.
    for d in (5, 6, 7, 8, 9):
        await _task(s, f"w{d}", "alice", datetime(2026, 10, d, 16, 31, tzinfo=SYD), WEEKDAY)
    # And one typed task that sat waiting for an approval that never came. The
    # second row is a follow-up the person typed themselves, which is still
    # stored; the progress replies that used to sit here are not.
    await _task(s, "typed", "alice", datetime(2026, 10, 1, 10, 0, tzinfo=SYD),
                "Draft the board paper and email it to the CFO.",
                extra=[(timedelta(hours=3), "Any update on the board paper?")])
    s.add(ConversationAudit(conversation_id="typed", records=1, approvals_requested=1))
    s.add(ConversationApproval(conversation_id="typed", action="outlook/SendEmailWithAttachments", requested=1))
    await s.commit()


async def test_derive_recognises_schedules_and_wastage(session):
    await _seed(session)
    stats = await derive_all(session, now=NOW)
    assert stats["schedules"] == 2

    by_user = {s.user_id: s for s in (await session.execute(select(Schedule))).scalars()}
    bob, alice = by_user["bob"], by_user["alice"]
    assert (bob.cadence, bob.runs) == ("hourly", 30)
    assert bob.setup_conversation_id == "setup"
    assert bob.off_hours_runs == 14  # of 30, read from each run's own start time
    assert alice.cadence_label == "Weekdays at 16:31"
    # How many runs came back with nothing is not stored for either of them, and
    # is not recomputed as zero: that would say every run of every schedule
    # found something (``docs/specs/prompts-only-retention.md``).
    assert bob.empty_runs is None and alice.empty_runs is None
    assert bob.active_seconds is None and alice.active_seconds is None

    kinds = {i.conversation_id: i.kind for i in (await session.execute(select(ConversationInsight))).scalars()}
    assert kinds["h0"] == "scheduled"  # the first run, relabelled retroactively
    assert kinds["setup"] == "schedule_setup"
    assert kinds["typed"] == "typed"

    typed = await session.get(ConversationInsight, "typed")
    # Still stalled: the audit log says an approval was asked for and never
    # answered, and nothing has happened on the task since. How long anybody
    # waited was measured from the gaps between Copilot's replies, so it is
    # NULL — including ``waited_for_approval``, which was a reply-derived flag.
    assert typed.stalled_on_approval is True
    assert typed.waiting_seconds is None and typed.longest_wait_seconds is None
    assert typed.waited_for_approval is None
    assert typed.empty_result is None

    # Off-hours used to be outranked by "runs that find nothing"; with that
    # finding gone, running far too often is the strongest thing left to say
    # about Bob's schedule, and it is read from its cadence alone.
    assert "a daily or working-hours schedule usually serves the same need" in bob.suggestion

    found = {(f.kind, f.user_id) for f in (await session.execute(select(Finding))).scalars()}
    assert ("over_frequent", "bob") in found
    assert ("off_hours", "bob") in found
    assert ("stalled", "alice") in found
    # The finding kind itself is gone, so nobody gets one — not even by name.
    assert not any(k == "empty_runs" for k, _ in found)


async def test_a_single_run_is_not_a_schedule_until_the_second_arrives(session):
    session.add(AppConfig(id=1, time_zone="Australia/Sydney"))
    await _task(session, "a1", "alice", datetime(2026, 10, 5, 7, 34, tzinfo=SYD), WEEKDAY)
    await session.commit()
    await derive_all(session, now=NOW)
    assert (await session.get(ConversationInsight, "a1")).kind == "typed"

    await _task(session, "a2", "alice", datetime(2026, 10, 12, 7, 39, tzinfo=SYD), WEEKDAY)
    await session.commit()
    await derive_all(session, now=NOW)
    assert (await session.get(ConversationInsight, "a1")).kind == "scheduled"
    assert (await session.get(ConversationInsight, "a2")).kind == "scheduled"


async def test_first_run_after_a_setup_at_the_asked_time_is_likely_scheduled(session):
    session.add(AppConfig(id=1, time_zone="Australia/Sydney"))
    await _task(session, "setup", "alice", datetime(2026, 9, 30, 14, 28, tzinfo=SYD),
                "Every Monday at 7:30am, review my inbox and tell me what I owe people.")
    session.add(ConversationAudit(conversation_id="setup", records=1, set_up_schedule=True))
    await _task(session, "run1", "alice", datetime(2026, 10, 5, 7, 34, tzinfo=SYD),
                "Review Alice's inbox for emails received during the previous seven days.")
    await _task(session, "other", "alice", datetime(2026, 10, 5, 13, 0, tzinfo=SYD), "Something else")
    await session.commit()
    await derive_all(session, now=NOW)
    assert (await session.get(ConversationInsight, "run1")).kind == "likely_scheduled"
    assert (await session.get(ConversationInsight, "other")).kind == "typed"


async def test_edited_schedule_versions_are_one_schedule(session):
    session.add(AppConfig(id=1, time_zone="Australia/Sydney"))
    v1 = "Review files accessible to Alice created today and email a summary to Alice."
    v2 = "Review files accessible to Alice created today and email a summary to Alice only."
    for d in (1, 2):
        await _task(session, f"v1-{d}", "alice", datetime(2026, 10, d, 16, 31, tzinfo=SYD), v1)
    for d in (5, 6, 7):
        await _task(session, f"v2-{d}", "alice", datetime(2026, 10, d, 16, 31, tzinfo=SYD), v2)
    await session.commit()
    await derive_all(session, now=NOW)
    schedules = (await session.execute(select(Schedule))).scalars().all()
    assert len(schedules) == 1
    assert (schedules[0].versions, schedules[0].runs) == (2, 5)


async def test_approval_fatigue_and_never_ran(session):
    session.add(AppConfig(id=1))
    await _task(session, "t1", "mateo", NOW - timedelta(days=10), "Build me a calendar of events")
    session.add(ConversationApproval(conversation_id="t1", action="outlook_calendar/CreateEvent", requested=47, granted_once=47))
    await _task(session, "s1", "mateo", NOW - timedelta(days=9), "Every weekday at 7:30am, prep my day")
    session.add(ConversationAudit(conversation_id="s1", records=1, set_up_schedule=True))
    await session.commit()
    await derive_all(session, now=NOW)
    found = {f.kind: f for f in (await session.execute(select(Finding))).scalars()}
    assert found["approval_fatigue"].weight == 47
    assert "47 times in a single task" in found["approval_fatigue"].detail
    assert found["never_ran"].user_id == "mateo"


async def test_approval_fatigue_across_tasks_is_one_finding(session):
    session.add(AppConfig(id=1))
    for i in range(4):
        await _task(session, f"t{i}", "lucia", NOW - timedelta(days=5 - i), f"Upload batch {i}")
        session.add(ConversationApproval(conversation_id=f"t{i}", action="sharepoint_onedrive/UploadFileContent",
                                 requested=12 + i, granted_once=12 + i))
    await session.commit()
    await derive_all(session, now=NOW)
    found = [f for f in (await session.execute(select(Finding))).scalars() if f.kind == "approval_fatigue"]
    assert len(found) == 1
    f = found[0]
    assert f.severity == "high" and f.weight == 12 + 13 + 14 + 15
    assert f.conversation_id == "t3"
    assert "across 4 tasks" in f.detail and "15 in one of them" in f.detail


async def test_exclusions_drop_test_activity_from_figures(session):
    await _seed(session)
    cfg = await session.get(AppConfig, 1)
    cfg.exclusion_phrases = ["summarize emails received"]
    await session.commit()
    await derive_all(session, now=NOW)

    assert (await session.get(ConversationInsight, "h0")).excluded is True
    everything = await metrics.summary(session, f=TaskFilter(include_excluded=True))
    counted = await metrics.summary(session, f=TaskFilter())
    assert everything["tasks"] - counted["tasks"] == 30
    assert all(s["user_id"] != "bob" for s in await metrics.schedules_list(session, f=TaskFilter()))
    # Excluding the brief takes Bob's schedule out of the figures, so every
    # finding about it goes with it — this used to name the empty-runs finding,
    # which no longer exists, so it checks the whole person instead.
    assert all(f["user_id"] != "bob" for f in await metrics.findings_list(session, f=TaskFilter()))


async def test_task_kind_filter_and_summary_split(session):
    await _seed(session)
    await derive_all(session, now=NOW)
    summary = await metrics.summary(session, f=TaskFilter())
    assert summary["scheduled_tasks"] == 35
    # How many of those runs came back with nothing is answered *unavailable*,
    # not 0 — a zero here would read as thirty-five useful runs.
    assert summary["empty_scheduled_runs"] is None
    typed = await metrics.tasks_table(session, f=TaskFilter(kinds=["typed"]))
    assert {t["conversation_id"] for t in typed} == {"typed"}
    detail = await metrics.task_detail(session, "h3")
    assert detail["task"]["kind"] == "scheduled"
    assert detail["task"]["schedule_label"] == "Every hour"
    assert detail["task"]["empty_result"] is None


async def test_a_schedule_says_how_much_was_written(session):
    """Counts for the locked panel, beside a brief a viewer may not read (#19).

    Words across every message of every run — which is every *prompt* of every
    run, because prompts are all that is stored. ``messages.word_count`` is a
    whitespace-split word count, so the field is called ``word_count``.

    There is no ``response_count`` in the row any more. It counted replies, and
    a 0 beside a prompt count of 5 would have read as five runs Copilot never
    answered (``docs/specs/prompts-only-retention.md``).
    """
    await _seed(session)
    await derive_all(session, now=NOW)
    rows = {s["user_id"]: s for s in await metrics.schedules_list(session, f=TaskFilter())}

    alice = rows["alice"]  # five weekday runs, one prompt each
    assert alice["prompt_count"] == 5
    assert "response_count" not in alice
    assert alice["word_count"] == 5 * len(WEEKDAY.split())

    detail = await metrics.schedule_detail(session, alice["schedule_id"])
    assert detail["word_count"] == alice["word_count"]
    assert detail["prompt_count"] == 5

    bob = rows["bob"]  # thirty hourly runs of the same one-line brief
    assert bob["prompt_count"] == 30
    assert bob["word_count"] == 30 * len(HOURLY.split())


async def test_derive_is_idempotent(session):
    await _seed(session)
    first = await derive_all(session, now=NOW)
    second = await derive_all(session, now=NOW)
    assert first == second


async def _other_app_history(s, prefix: str, conversations: int, *, each: int = 4) -> None:
    """Copilot Chat history: real rows, not one of them a Cowork task.

    Enrichment is ungated — ``worker.audit`` matches audit records for every
    Copilot app, not just Cowork — so each of these conversations gets an audit
    row and an approval row too, the same way a real tenant's would. They are
    here so that the test below pins all four queries rather than only the one
    over ``messages``: every one of them carries bulk in a column the analysis
    does not read, so loading the whole row shows up in the measurement.
    """
    # Every row is a prompt — the schema allows no other kind — so this is a
    # long question somebody typed, not an answer.
    text = "Tell me in detail what I should do about this, and why. " * 10
    models = [f"gpt-6.1-{n}-preview-2026-10-01-{'x' * 40}" for n in range(8)]
    action = "sharepoint_onedrive/UploadFileContent?" + "p" * 600
    rows = []
    for c in range(conversations):
        tid = f"{prefix}-{c}"
        start = datetime(2026, 10, 7, 1, 0, tzinfo=timezone.utc) + timedelta(minutes=c)
        for m in range(each):
            rows.append({
                "conversation_id": tid, "message_id": f"{tid}-{m}", "user_id": "bob",
                "kind": "prompt",
                "created_at": start + timedelta(seconds=30 * m),
                "text": text, "text_length": len(text), "word_count": len(text.split()),
                "app_class": app_class("BizChat"), "conversation_type": "bizchat",
            })
        s.add(ConversationAudit(conversation_id=tid, records=2, models=list(models),
                                primary_model=models[0], tool_calls=3, files_created=1))
        s.add(ConversationApproval(conversation_id=tid, action=action, requested=2, granted_once=2))
    s.add_all(Message(**r) for r in rows)
    await s.flush()
    await rebuild_conversations(s, [f"{prefix}-{c}" for c in range(conversations)])
    await s.commit()


async def test_derive_ignores_history_from_the_other_copilot_apps(session):
    """Issue #94: memory followed how much history there was, not how much Cowork.

    ``_load`` read the whole ``messages`` table with no ``WHERE`` and threw away
    the 97% that is not Cowork one line later, in Python. At 25,000 people that
    was 2.3 GB of rows fetched to answer a question about 3% of them.

    What is pinned here is the shape, not a byte count: eleven times as much
    Copilot Chat history must not move what the pass allocates, and must not
    change a single figure it reports. A measurement that only checked the
    figures would have passed before the fix as well.

    All four of the pass's reads are covered, because the fixture gives the
    other apps' conversations audit rows and approval rows as well as messages:
    dropping the Cowork filter from any one of the four, or going back to
    loading whole rows rather than the columns the rules read, moves this number.
    """
    await _seed(session)
    await _other_app_history(session, "chat", 100)

    tracemalloc.start()
    small = await derive_all(session, now=NOW)
    _, small_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    await _other_app_history(session, "chat2", 1000)

    tracemalloc.start()
    large = await derive_all(session, now=NOW)
    _, large_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    # Eleven times the Copilot Chat history, and every Cowork figure identical.
    assert large == small
    # The 4,400 extra messages are 1.8 MB of text on their own, so reading them
    # cannot hide inside this margin; not reading them costs nothing.
    assert large_peak - small_peak < 512 * 1024, (
        f"derive_all allocated {(large_peak - small_peak) / 1024:.0f} KiB more "
        "once other Copilot apps had history — it is reading rows it discards"
    )


# --- who may see which schedule -------------------------------------------------------
@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(oid, 'viewer', oid=oid)}"}


async def test_my_schedules_and_findings_are_mine(client):
    async with SessionLocal() as s:
        await _seed(s)
        await derive_all(s, now=NOW)
        bobs = (await s.execute(select(Schedule.schedule_id).where(Schedule.user_id == "bob"))).scalar_one()
    mine = (await client.get("/metrics/me/schedules?user=bob", headers=_as("alice"))).json()
    assert {s["user_id"] for s in mine} == {"alice"}
    findings = (await client.get("/metrics/me/findings", headers=_as("alice"))).json()
    assert {f["user_id"] for f in findings} == {"alice"}
    r = await client.get(f"/metrics/me/schedules/{bobs}", headers=_as("alice"))
    assert r.status_code == 404
    assert (await client.get(f"/metrics/me/schedules/{bobs}", headers=_as("bob"))).status_code == 200
