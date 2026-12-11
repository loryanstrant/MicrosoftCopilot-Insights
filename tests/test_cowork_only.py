"""What widened to every Copilot app, and what deliberately did not.

Phase 3 (issue #18) widened collection from Copilot Cowork to every Copilot
app, phase 5 (issue #13) added the Usage page, which reports on all of them,
and phase 7 (issue #22) widened the *analysis* — so a Copilot Chat conversation
is now judged on the quality of what the person typed, and counted as work owed
on the administration page.

Phase 7b then widened the pages that can honestly show every app — Conversations,
Use cases, Opportunities and Patterns — and moved the app slicer into the shared
filter bar. Phase 7c widened the coaching surfaces: Prompt quality, People
coaching, *Your coaching* and *How you compare* now count a prompt somebody
typed into any Copilot app, which is what the judging in 7a was paid for.

Three things deliberately did **not** widen, and each is pinned here because the
figures are plausible either way and nothing else would catch a drift:

1. **The pages that are about Cowork.** Schedules, Wastage, Tools & models, the
   credit share and the outcome of a handed-over task exist to account for work
   somebody delegated; a chat prompt has no answer for any of them. The clause
   they carry is ``shared.models.COWORK_ONLY``, and grep for it finds every
   query that has it. Which pages kept it is ``docs/parity.md`` → *Keep
   Cowork-only*; a page widens by asking for it (``TaskFilter.cowork_only``),
   never by accident.
2. **What "has used Cowork" counts.** Somebody who has only ever used Copilot
   Chat still has no Cowork activity: the Cowork task counts, the adoption
   figures and the Cowork column on the directory read them as nobody, because
   that is what they are. What changed in 7b is the slicers — their
   conversations are on screen, and a slicer that cannot select a row it is
   shown beside is worse than one offering a choice that comes back empty
   (``docs/parity.md`` row 33) — and in 7c the coaching populations, because the
   comparison is now a comparison of prompt quality across every app and a
   colleague who only types questions into Copilot Chat is genuinely one of the
   people the viewer is being compared with.
3. **The per-task credit figures.** A day's credits that could not be tied to a
   single task are shared across that person's *Cowork* tasks by working time
   (:mod:`worker.taskcredits`), so a wider denominator would thin every Cowork
   task's estimate by however much else they did that day.

The other side of the same line — that :mod:`api.usage` never acquires the
Cowork clause — is pinned in ``tests/test_usage.py``.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from typing import Any

from sqlalchemy import func, select

from api import metrics
from api.metrics import TaskFilter
from api.routers import admin
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    ConversationAnalysis,
    ConversationCredit,
    ConversationInsight,
    CreditSession,
    EntraUser,
    LicensedUser,
    Message,
    UseCase,
    UseCaseLabel,
)
from tests._payloads import BIZCHAT
from tests.test_analysis import FakeProvider
from tests.test_app_filter import ORG, _as, client  # noqa: F401  (client is a fixture)
from tests.test_derive import NOW, _seed, _task as _cowork_task
from worker import taskcredits
from worker.analysis import CLASSIFIED_KINDS, build_inputs, candidates, run_analysis
from worker.transforms import ORIGIN_SYSTEM
from worker.derive import derive_all
from worker.conversations import rebuild_conversations

CHAT_AT = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)

#: The unit Microsoft returns a credit figure in, as the collector stores it.
UNIT = "copilotCredit"

#: 5 October, the day Alice runs her weekday Cowork schedule. The credit test
#: below puts a chat conversation and a second Cowork task inside the same hour
#: as that run, so a share-out really has something to share.
COWORK_DAY = date(2026, 10, 5)


def _chat_message(tid: str, user: str, mid: str, at: datetime, text: str) -> dict:
    """One Copilot Chat prompt, stamped as the collector stamps it."""
    return {
        "conversation_id": tid,
        "message_id": mid,
        "user_id": user,
        "kind": "prompt",
        "created_at": at,
        "text": text,
        "text_length": len(text),
        "word_count": len(text.split()),
        "app_class": BIZCHAT,
        "conversation_type": "bizchat",
        "prompt_origin": "typed",
    }


async def _copilot_chat(
    s, tid: str = "chat-1", user: str = "alice", at: datetime = CHAT_AT
) -> None:
    """Collect one Copilot Chat conversation, the long way round: the prompt
    message in, then the same rollup the worker runs, so the task row says what
    the real one would.

    ``at`` is when it was typed. It only matters to the credit test below, which
    needs the conversation to run at the same time as a Cowork task.

    No reply is collected: ``messages`` only ever holds a prompt now
    (``ck_messages_prompt_only``), so this stops at the one message that is
    actually stored rather than a second one standing in for Copilot's answer.
    """
    s.add(Message(**_chat_message(tid, user, f"{tid}-p", at, "What is our leave policy?")))
    await s.flush()
    await rebuild_conversations(s, [tid])


async def test_a_copilot_chat_conversation_is_on_no_cowork_page(session):
    await _seed(session)
    await derive_all(session, now=NOW)
    summary = await metrics.summary(session, f=TaskFilter())
    everything = await metrics.summary(session, f=TaskFilter(include_excluded=True))
    days = await metrics.daily(session, f=TaskFilter())
    fresh = await metrics.freshness(session)

    await _copilot_chat(session)
    await session.commit()
    await derive_all(session, now=NOW)

    # Not one figure moves, including the "show excluded activity" view: it
    # relaxes the test-activity filter, not the app one.
    assert await metrics.summary(session, f=TaskFilter()) == summary
    assert await metrics.summary(session, f=TaskFilter(include_excluded=True)) == everything
    assert await metrics.daily(session, f=TaskFilter()) == days
    assert await metrics.freshness(session) == fresh

    listed = await metrics.tasks_table(session, f=TaskFilter(include_excluded=True))
    assert "chat-1" not in {t["conversation_id"] for t in listed}

    # The Conversations page asks for every app, and then it is listed — with the
    # app it was typed into, and marked as not a Cowork task so the parts of the
    # detail panel that only a handed-over task can answer are left off.
    wide = await metrics.tasks_table(
        session, f=TaskFilter(include_excluded=True, cowork_only=False)
    )
    row = next(t for t in wide if t["conversation_id"] == "chat-1")
    assert row["app_name"] and row["app_name"] != "Unknown"
    assert row["is_cowork"] is False
    # And it opens, because a row somebody can see is a row they can open.
    detail = await metrics.task_detail(session, "chat-1")
    assert detail is not None
    assert detail["task"]["is_cowork"] is False
    assert detail["task"]["credits"] is None
    # No outcome key at all, not a null one: the task payload dropped it rather
    # than sending an unavailable figure as a value.
    assert "outcome" not in detail["task"]
    # A Cowork task still reads as one from the same function.
    assert (await metrics.task_detail(session, "typed"))["task"]["is_cowork"] is True


async def test_somebody_who_has_only_used_copilot_chat_has_no_cowork_activity(session):
    """Dana is in the directory with a licence and one Copilot Chat
    conversation. Every Cowork figure that counts her work has to read her as
    nobody who has used Cowork — otherwise she pads adoption and the Cowork
    counts with work nobody handed over.

    Two things about her deliberately do count her. The slicers, since phase 7b:
    her conversation is listed on Conversations, so she has to be selectable
    beside it (``docs/parity.md`` row 33). And the coaching populations, since
    phase 7c: the comparison compares prompt quality across every app, so she is
    a colleague the viewer is genuinely compared with.
    """
    await _seed(session)
    session.add(EntraUser(user_id="dana", display_name="Dana", department="Finance"))
    session.add(LicensedUser(user_id="dana"))
    await session.flush()
    await _copilot_chat(session, tid="chat-dana", user="dana")
    await session.commit()
    await derive_all(session, now=NOW)

    options = await metrics.filter_options(session)
    assert "dana" in {p["id"] for p in options["users"]}
    # And the app slicer offers the app she used, from the same payload.
    assert "Copilot Chat" in options["apps"]
    assert "Cowork" in options["apps"]

    directory = {u["user_id"]: u for u in await metrics.directory_users(session)}
    assert directory["dana"]["tasks"] == 0  # listed, with nothing to her name

    # And she counts towards the organisation Alice is compared against: Bob and
    # Dana, two peers. This expectation was 1 until phase 7c, when the
    # comparison stopped being a comparison of delegation and became one of
    # prompt quality — Dana's prompts are judged on the same scale and shown on
    # the same coaching pages, so excluding her both understated the group and
    # withheld an average that is safe to show (``api.metrics.personal_comparison``).
    assert (await metrics.personal_comparison(session, "alice"))["org_peers"] == 2


async def test_a_copilot_chat_conversation_is_analysed_by_the_chat_judge(session):
    """Phase 7's widening, from the outside.

    A typed Copilot Chat prompt is work somebody did and can be coached on, so
    it is a candidate. What it is *not* is a Cowork delegation: judged against
    the Cowork prompt it would be marked down for lacking a deliverable,
    guardrails and a finish line it was never meant to have. So it arrives
    carrying the chat judge, and it is not exempt from the sample the way a
    Cowork task is.
    """
    await _seed(session)
    await _copilot_chat(session)
    await session.commit()
    await derive_all(session, now=NOW)

    found = {c.conversation_id: c for c in await candidates(session)}
    chat = found["chat-1"]
    assert chat.mode == "chat"
    assert chat.app  # which app it was typed into, for the judge to read
    assert chat.always_analysed is False
    # …and nothing about Cowork changed: Alice's typed board paper is still
    # judged by the Cowork prompt and still exempt from the sample.
    assert found["typed"].mode == "cowork"
    assert found["typed"].always_analysed is True
    assert found["typed"].app is None


async def test_the_sample_leaves_out_chat_and_never_a_cowork_task(session):
    """Under the *sample* scope a busy week of Cowork tasks must not crowd out
    the chat sample, and the sample must never drop a Cowork task — the Cowork
    pages account for every one of them."""
    await _seed(session)
    for i in range(3):
        await _copilot_chat(session, tid=f"chat-{i}")
    await session.commit()
    await derive_all(session, now=NOW)

    sampled = await candidates(session, scope="sample", sample_per_week=1)
    ids = {c.conversation_id for c in sampled}
    # Alice's three chat conversations fall in one week: one place, so two go.
    assert len([c for c in sampled if c.mode == "chat"]) == 1
    # Every Cowork task is still there, all five weekday runs' worth and more.
    everything = await candidates(session)
    assert {c.conversation_id for c in everything if c.mode == "cowork"} <= ids


async def test_a_chat_conversation_is_judged_by_the_chat_prompt_and_stored(session):
    """The whole of 7a, end to end: collected, judged by the chat prompt, and
    stored with the four chat levers scored and no outcome against it."""
    await _seed(session)
    await _copilot_chat(session)
    await session.commit()
    await derive_all(session, now=NOW)

    fake = FakeProvider()
    stats = await run_analysis(SessionLocal, provider=fake, model="m")
    assert stats["failed"] == 0

    sent = next(c for c in fake.calls if c.get("brief", "").startswith("What is our leave"))
    # The chat payload is minimal on purpose: no guardrails lever to flag, and
    # no Purview record of a chat turn to summarise.
    assert "guardrails_needed" not in sent and "audit" not in sent
    assert sent["app"]

    row = await session.get(ConversationAnalysis, "chat-1")
    assert row is not None and row.status == "ok"
    assert row.delegation_score is not None
    # The three Cowork levers did not apply and did not drag the score down.
    assert row.deliverable is None and row.guardrails is None and row.done_criteria is None
    # Nothing ran, so nothing measured an outcome.
    assert row.outcome is None and row.outcome_reason is None


#: The personal pages that deliberately stayed Cowork when the coaching above
#: them widened in phase 7c. Each route says why in its own docstring
#: (``api/routers/metrics.py``): a schedule is a brief Cowork re-runs, a tool row
#: comes from the Purview record of a Cowork run, a wastage finding is about a
#: handed-over task, a credit figure is shared across Cowork tasks only, and
#: *Your tasks over time* is Cowork because it is drawn beside *Your prompts over
#: time* and widening it would draw the same line twice.
ME_COWORK_ONLY_PATHS = (
    "/metrics/me/daily",
    "/metrics/me/tools",
    "/metrics/me/schedules",
    "/metrics/me/findings",
    "/metrics/me/costs",
)


async def _coached_chat(tid: str = "chat-1", user: str = "alice") -> None:
    """One Copilot Chat conversation of this person's, with a judged brief
    against it — which is the state phase 7a leaves behind and the state the
    coaching pages have to read.

    The analysis row is written rather than judged by a provider: what is under
    test here is which pages count it, and ``run_analysis`` is exercised against
    the chat judge in its own test above.
    """
    async with SessionLocal() as s:
        await _copilot_chat(s, tid=tid, user=user)
        s.add(
            ConversationAnalysis(
                conversation_id=tid,
                status="ok",
                use_case="Policy questions",
                scored=True,
                delegation_score=6,
                coaching_tip="Say which policy you mean.",
            )
        )
        # A use case needs a catalogue entry to be grouped under, the same way a
        # Cowork label does, or the coaching page can count the conversation and
        # still have nowhere to show it.
        s.add(UseCase(use_case_id="policy-questions", name="Policy questions"))
        s.add(
            UseCaseLabel(
                label_key="policy questions",
                label="Policy questions",
                use_case_id="policy-questions",
            )
        )
        await s.commit()
        await derive_all(s, now=NOW)
        await s.commit()


async def test_the_coaching_pages_count_a_prompt_typed_into_any_app(client):  # noqa: F811
    """Phase 7c, over HTTP and from both sides at once (acceptance 7c.2 and 7c.3).

    A judged Copilot Chat prompt has to be counted by every coaching surface —
    *Your coaching*, the same person's page as a colleague reads it, and the
    organisation Prompt quality page — and it has to move nothing on the
    personal pages that stayed about handed-over work. Measuring those before
    the conversation exists and again afterwards is the only thing that proves
    the second half: comparing ``?app=`` against no ``app=`` would still pass if
    chat had been leaking into them all along.

    The outcome figures are checked here too, because they are the one thing on
    a widened page that did not widen: a chat turn has no audit record to read
    an outcome from, so counting it would turn "how did the work go" into a
    figure that falls whenever somebody asks more questions.
    """
    async with SessionLocal() as s:
        await _seed(s)
        (await s.get(AppConfig, 1)).org_view_group_id = ORG
        await s.commit()
        await derive_all(s, now=NOW)
        await s.commit()

    async def get(path: str) -> Any:
        r = await client.get(path, headers=_as("alice"))
        assert r.status_code == 200, (path, r.text)
        return r.json()

    before = {path: await get(path) for path in ME_COWORK_ONLY_PATHS}
    # Alice's Cowork figures are really there, so "unchanged" at the end is not
    # two empty payloads agreeing with each other.
    assert before["/metrics/me/daily"], "Alice has Cowork days of her own to move"
    assert before["/metrics/me/schedules"], "…a schedule…"
    assert before["/metrics/me/findings"], "…a wastage finding…"
    assert before["/metrics/me/tools"]["coverage"]["tasks"] > 0, "…and audited tasks"
    org_before = await get("/metrics/analysis")
    mine_before = await get("/metrics/me/analysis")

    await _coached_chat()

    mine = await get("/metrics/me/analysis")
    named = await get("/metrics/personal/alice/analysis")
    org = await get("/metrics/analysis")

    # Counted, and shown: one more scored brief, and the conversation itself is
    # in the coached list under the figures rather than only in the average.
    assert mine["scored"] == mine_before["scored"] + 1
    assert "chat-1" in {r["conversation_id"] for r in mine["recent"]}
    # People coaching answers the same, because it is the same function: her own
    # page and the page her manager reads must never disagree about what is
    # being coached.
    assert named["scored"] == mine["scored"]
    assert "chat-1" in {r["conversation_id"] for r in named["recent"]}
    assert org["scored"] == org_before["scored"] + 1
    assert "Policy questions" in {u["use_case"] for u in org["use_cases"]}

    # And the slicer still gives back exactly the Cowork-only figure the page
    # showed before it widened, which is what makes the widening a choice the
    # reader can undo rather than a number they have lost.
    assert (await get("/metrics/analysis?app=Cowork"))["scored"] == org_before["scored"]

    # Outcomes did not widen with the page they sit on.
    assert org["outcomes"] == org_before["outcomes"]
    assert org["completed_pct"] == org_before["completed_pct"]
    assert mine["outcomes"] == mine_before["outcomes"]

    # Her own conversation list covers every app too, so the coaching above it
    # cannot link her to a conversation that is missing from her own list.
    assert "chat-1" in {t["conversation_id"] for t in await get("/metrics/me/tasks")}

    for path in ME_COWORK_ONLY_PATHS:
        assert await get(path) == before[path], f"{path} counted a chat conversation"


async def test_the_one_all_app_figure_on_wastage_counts_every_app(client):  # noqa: F811
    """Phase 7d, over HTTP and from both sides at once (acceptance 7d.1).

    Wastage gained one figure that is not about Cowork: the Copilot licences
    nobody is using. Dana holds one and has handed nothing over, so before she
    uses anything she is on that count. Then she asks Copilot Chat a question
    and she is not — because the count is of people who used no Copilot app at
    all, never of people who did not use Cowork. Erin, who used nothing
    anywhere, stays on it, so the figure really moved by one rather than the
    route having quietly broken.

    The second half is the one a ``?app=`` comparison cannot prove:
    ``/metrics/findings`` itself must not move. Every row it serves is about a
    Cowork schedule, a run or an approval, and
    ``tests/test_app_filter.py::COWORK_ONLY_PATHS`` holds it to that. This
    phase puts a figure *beside* those findings on the page, never inside them,
    which is why it is a route of its own.
    """
    async with SessionLocal() as s:
        await _seed(s)
        (await s.get(AppConfig, 1)).org_view_group_id = ORG
        # Alice is already in the directory with her Cowork tasks; these two
        # are new, hold a licence, and have handed nothing over.
        for user_id, name in (("dana", "Dana"), ("erin", "Erin")):
            s.add(EntraUser(user_id=user_id, display_name=name, department="Archive"))
        for user_id in ("alice", "dana", "erin"):
            s.add(LicensedUser(user_id=user_id))
        await s.commit()
        await derive_all(s, now=NOW)
        await s.commit()

    async def get(path: str) -> Any:
        r = await client.get(path, headers=_as("alice"))
        assert r.status_code == 200, (path, r.text)
        return r.json()

    cowork_before = await get("/metrics/findings")
    # Alice's Cowork findings are really there, so "unchanged" at the end is not
    # two empty payloads agreeing with each other.
    assert cowork_before, "the world has Cowork wastage findings to move"

    before = await get("/metrics/findings/licences")
    assert len(before) == 1
    assert before[0]["kind"] == "unused_licences"
    assert before[0]["weight"] == 2  # Dana and Erin
    assert before[0]["evidence"]["licensed"] == 3
    # Nobody's finding: the names stay on *Laggards & pairs*, which is the page
    # that prints what may and may not be done with them above the list
    # (``docs/implementation/07-privacy-and-data.md`` → P3).
    assert before[0]["user_id"] is None and before[0]["user_name"] is None
    assert "Dana" not in before[0]["detail"]

    async with SessionLocal() as s:
        await _copilot_chat(s, tid="chat-dana", user="dana")
        await s.commit()
        await derive_all(s, now=NOW)
        await s.commit()

    after = await get("/metrics/findings/licences")
    assert after[0]["weight"] == 1, "a question typed into Copilot Chat is Copilot use"
    assert after[0]["evidence"]["licensed"] == 3, "her licence did not go anywhere"

    # And the Cowork half of the same page did not notice her at all.
    assert await get("/metrics/findings") == cowork_before


async def test_a_copilot_chat_conversation_takes_no_share_of_credits(session):
    """A day's credits that Microsoft's billing sessions cannot tie to a single
    task are shared across that person's Cowork tasks by working time
    (:mod:`worker.taskcredits`). Alice's Copilot Chat conversation must not take
    a cut, even though it ran inside the very hour that was billed: it is not
    work she handed over, and putting it in the denominator would thin every
    Cowork task's estimate by however much else she did that day.

    The mechanism is the measured path, not the retired upload: the chat
    conversation is excluded because ``worker.taskcredits`` only ever reads
    Cowork tasks (``shared.models.COWORK_ONLY``).
    """
    await _seed(session)
    # A second Cowork task of Alice's in the same hour, so the hour's credits
    # are shared out rather than matched one-to-one — a share-out being the
    # arithmetic a chat conversation could thin.
    await _cowork_task(
        session, "w5-again", "alice", datetime(2026, 10, 5, 5, 45, tzinfo=timezone.utc),
        "Check the files created this afternoon as well.",
    )
    # …and her chat question, typed between the two of them.
    await _copilot_chat(session, at=datetime(2026, 10, 5, 5, 35, tzinfo=timezone.utc))
    await session.commit()
    await derive_all(session, now=NOW)

    # One billing session covering the whole hour: both Cowork tasks and the
    # chat conversation ran inside it, and 100 credits were billed for it.
    session.add(CreditSession(
        session_id="bill-1", user_id="alice",
        started_at=datetime(2026, 10, 5, 5, 0, tzinfo=timezone.utc),
        ended_at=datetime(2026, 10, 5, 6, 0, tzinfo=timezone.utc),
        consumed_quantity=100.0, unit=UNIT, usage_date=COWORK_DAY,
    ))
    await session.commit()

    await taskcredits.match_task_credits(SessionLocal, now=NOW)

    rows = {
        row.conversation_id: row
        for row in (await session.execute(
            select(ConversationCredit).where(ConversationCredit.user_id == "alice")
        )).scalars()
    }
    # The chat conversation ran in the billed hour and carries nothing.
    assert "chat-1" not in rows
    assert set(rows) == {"w5", "w5-again"}
    # Her two Cowork tasks worked the same length of time, so they take half the
    # hour's credits each — not a third each, which is what a denominator with
    # the chat conversation in it would have given them.
    assert round(rows["w5"].credits, 6) == 50.0
    assert round(rows["w5-again"].credits, 6) == 50.0


async def test_the_administration_page_counts_every_app(session):
    """One of the two pages that are deliberately not gated (Usage is the
    other). It exists to report what collection holds, so a Copilot Chat
    conversation has to show up here — a gate would hide the widened collection
    from the page that reports it."""
    await _seed(session)
    before = (await admin.overview(session=session))["data"]
    await _copilot_chat(session)
    await session.commit()
    after = (await admin.overview(session=session))["data"]
    assert after["conversations"] == before["conversations"] + 1
    # It is not a Cowork task…
    assert after["cowork_tasks"] == before["cowork_tasks"]
    # …but since phase 7 it is work genuinely owed, so it is one more waiting to
    # be analysed. "Waiting" counts what is eligible and unsettled rather than
    # subtracting what has been analysed from the Cowork total, which went
    # straight to zero the moment anything outside Cowork was judged.
    assert after["tasks_awaiting_analysis"] == before["tasks_awaiting_analysis"] + 1


async def test_waiting_to_be_analysed_is_what_the_next_run_would_pick_up(session):
    """"Waiting" is a figure an administrator watches drain, so it has to mean
    the same thing the worker means.

    It is asked in SQL (``api/routers/admin.py``) rather than by calling
    :func:`candidates`, which reads the whole tenant into memory, so the two can
    drift — and a count that can never reach zero reads exactly like a worker
    that has stopped. The two refusals that would strand it are both here: a
    recurring schedule is judged once, on its newest run, and a conversation
    whose only prompt was raised by something other than a person has no brief
    to judge and never will have.
    """
    await _seed(session)
    await _copilot_chat(session)
    await _copilot_chat(session, tid="chat-auto")
    for m in (
        await session.execute(select(Message).where(Message.conversation_id == "chat-auto"))
    ).scalars():
        if m.kind == "prompt":
            m.prompt_origin = ORIGIN_SYSTEM
    await session.flush()
    await rebuild_conversations(session, ["chat-auto"])
    await session.commit()
    await derive_all(session, now=NOW)

    cands = await candidates(session)
    inputs = await build_inputs(session, cands)
    # What the next run would actually send: a candidate that is scored but has
    # nothing typed in it is dropped while planning.
    owed = [c for c in cands if inputs[c.conversation_id].prompts or not c.scored]
    waiting = (await admin.overview(session=session))["data"]["tasks_awaiting_analysis"]
    assert waiting == len(owed)

    # And the two specifics, so a failure says which half drifted. The seeded
    # schedules run every weekday, and each is owed exactly one judgement — far
    # fewer than the number of runs sitting in the database.
    reps = [c for c in owed if c.schedule_id and not c.scored]
    assert reps and len(reps) == len({c.schedule_id for c in reps})
    runs = await session.scalar(
        select(func.count()).select_from(ConversationInsight).where(
            ConversationInsight.kind.in_(CLASSIFIED_KINDS),
            ConversationInsight.schedule_id.is_not(None),
        )
    )
    assert runs > len(reps)
    assert "chat-auto" not in {c.conversation_id for c in owed}
    assert "chat-1" in {c.conversation_id for c in owed}
