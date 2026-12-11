"""Azure OpenAI task analysis: what is sent, what is stored, and who sees it.

A fake provider stands in for Azure OpenAI, so these run offline and
deterministically.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import select

from api import metrics
from api.auth import create_access_token
from api.metrics import TaskFilter
from shared import governance as gov
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    EntraUser,
    JobRun,
    Message,
    MessageAnalysis,
    ConversationAnalysis,
)
from worker import analysis
from worker import brief_quality as bq
from worker.analysis import (
    CONFIDENCE_FIELDS,
    LEVERS,
    Candidate,
    Inputs,
    analysis_schema,
    build_inputs,
    candidates,
    merge_governance,
    prompt_rows,
    run_analysis,
    sample_per_person_per_week,
    to_row,
)
from worker.derive import derive_all
from worker.transforms import ORIGIN_SYSTEM
from tests.test_derive import NOW, _seed, _task


def lever_answer(rating: int | None) -> dict[str, object]:
    """One lever, answered the way the model is asked to answer it.

    ``None`` is the model saying the task did not need this lever. The three
    checks are cumulative, so a rating is just how far up them it got.
    """
    r = rating or 0
    return {
        "applies": rating is not None,
        "reason": "Because the task needed it." if rating is not None else "Not needed here.",
        "quote": "the words that cover it" if r else "",
        "present": r >= 1, "specific": r >= 2, "actionable": r >= 3,
        "tip": "Say which one you mean." if r < bq.MAX_RATING else "",
    }


class FakeProvider:
    """Answers like the model would; can be told to fail for some tasks."""

    #: Ratings out of 3. The three delegation levers are answered "didn't
    #: apply", which is what a model says about a task that only reads.
    LEVERS_DEFAULT: dict[str, int | None] = {
        "goal": 3, "context": 1, "sources": 2, "expectation": 2,
        "deliverable": None, "guardrails": None, "done_criteria": None,
    }

    def __init__(
        self, *, fail_on: tuple[str, ...] = (), rate_limit_on: tuple[str, ...] = (),
        levers: dict | None = None,
    ):
        self.calls: list[dict] = []
        self.fail_on = fail_on
        self.rate_limit_on = rate_limit_on
        self.levers = levers or dict(self.LEVERS_DEFAULT)

    async def complete_json(self, *, system, user, schema, schema_name):
        import json

        payload = json.loads(user)
        self.calls.append(payload)
        if schema_name == "prompt_governance":
            # split mode's second call: the payload is {"prompts": [{"index",
            # "text"}]}, not a task — there is no "brief" key to test fail_on
            # against, so this is answered on its own before anything below
            # (which assumes a task payload) ever looks at it.
            return {
                "prompts": [
                    {"index": p["index"], **{field: 1 for field in CONFIDENCE_FIELDS}}
                    for p in payload["prompts"]
                ]
            }
        if any(f in payload["brief"] for f in self.rate_limit_on):
            # Back-pressure, not a bad task: shaped so shared.llm.looks_rate_limited
            # recognises it, same as a real Azure OpenAI 429.
            raise RuntimeError("429 Too Many Requests: rate limit exceeded")
        if any(f in payload["brief"] for f in self.fail_on):
            raise RuntimeError("deployment not found")
        scored = payload["scored"]
        levers = self.levers if scored else {k: None for k in LEVERS}
        # In "split" mode the main call's schema leaves the confidences out of
        # each prompt entry — they come back on the governance-only call
        # above — so this looks at the schema it was actually given rather
        # than assuming "merged".
        governed = "name_confidence" in schema["properties"]["prompts"]["items"]["properties"]
        # The same reading of the schema for the levers: a Copilot Chat
        # conversation is offered four of them, and a fake that answered the
        # Cowork shape regardless would be answering something the product
        # rejects.
        offered = schema["properties"]
        # Volunteered in both modes, and neither schema asks for it. A model
        # that invents an outcome anyway must not get one onto the charts: with
        # no reply in the payload there is nothing to measure one from, so this
        # is here to prove that nothing reads it.
        outcome = {"outcome": "completed", "outcome_reason": "It did what was asked."}
        prompts: list[dict] = []
        if scored:
            # index 0 is the brief; every follow_up carries its own index, and
            # the judge is told to invent no others.
            for index in [0] + [f["index"] for f in payload["follow_ups"]]:
                entry = {"index": index, "sentiment": "neutral", "category": "draft"}
                if governed:
                    entry.update({field: 1 for field in CONFIDENCE_FIELDS})
                prompts.append(entry)
        return {
            **{lever: lever_answer(levers.get(lever)) for lever in LEVERS if lever in offered},
            **outcome,
            "task_type": "summarise",
            "business_function": "finance",
            "use_case": "inbox summary",
            "data_sources": ["email", "none"],
            "destinations": ["chat_reply"],
            "complexity": "low",
            "summary": "A summary.",
            "sentiment": "neutral",
            "insight": "A routine, well-handled delegation to Cowork.",
            "coaching_tip": "Say why you need it." if scored else "",
            "better_prompt": "Summarise my email for the board meeting." if scored else "",
            "prompts": prompts,
        }


async def _ready(s):
    await _seed(s)
    await derive_all(s, now=NOW)


# --- pure helpers -------------------------------------------------------------------
def test_schema_is_strict_and_complete():
    schema = analysis_schema()
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    # Neither the score nor the weakest lever is asked for: both are worked
    # out in code from the checks the model answered.
    assert "delegation_score" not in schema["properties"]
    assert "weakest_lever" not in schema["properties"]
    assert set(LEVERS) <= set(schema["properties"])
    goal = schema["properties"]["goal"]
    assert set(goal["properties"]) == {"applies", "reason", "quote", *bq.CHECKS, "tip"}


def _answers(ratings: dict[str, int | None]) -> dict[str, object]:
    return {lever: lever_answer(ratings.get(lever)) for lever in LEVERS}


def test_to_row_validates_enums_and_drops_pointless_rewrites():
    cand = Candidate("t1", True, None, "typed")
    row = to_row("t1", cand, {
        **_answers({"goal": 3, "context": 2, "sources": 2, "expectation": 2}),
        "outcome": "brilliant", "task_type": "nonsense", "business_function": "finance",
        "use_case": "  weekly   inbox review ", "data_sources": ["email", "made_up"],
        "destinations": ["none"], "complexity": "extreme",
        "coaching_tip": "Good.", "better_prompt": "Do the thing.",
    }, model="m", digest="d", brief="Do the thing.")
    # Four levers applied; the three delegation ones did not, and are stored
    # as "not applicable" rather than as a zero.
    assert row["levers_applied"] == 4
    assert row["deliverable"] is None and row["done_criteria"] is None
    assert row["goal"] == 3 and row["context"] == 2
    # 1 + 9 x (3x2 + 2 + 2 + 2) / (3x2 + 3 + 3 + 3) = 8.2 -> 8.
    assert row["delegation_score"] == 8
    assert row["framework_version"] == bq.FRAMEWORK_VERSION
    assert row["weakest_lever"] == "context"
    assert row["lever_detail"]["goal"]["quote"] == "the words that cover it"
    assert row["task_type"] == "other" and row["complexity"] == "medium"
    # The model volunteered an outcome and the row stores none: an outcome was
    # read from what Cowork reported back, which this product does not keep.
    # Stored as NULL rather than left out, so judging a task again clears an
    # outcome an older judgement had (``docs/specs/prompts-only-retention.md``).
    assert row["outcome"] is None and row["outcome_reason"] is None
    assert row["use_case"] == "Weekly inbox review"
    assert row["data_sources"] == ["email"] and row["destinations"] == []
    # Nothing was vague or missing, so there is nothing for a rewrite to fix.
    assert row["better_prompt"] is None


def test_the_audit_log_decides_guardrails_not_the_model():
    cand = Candidate("t1", True, None, "typed")
    said = _answers({"goal": 3})  # the model said guardrails did not apply
    outward = to_row("t1", cand, said, model="m", digest="d", guardrails_needed=True)
    # The task sent something and the brief set no limits, so the lever
    # applied and scores nothing. That is the coaching worth giving.
    assert outward["guardrails"] == 0 and outward["levers_applied"] == 2
    inward = to_row("t1", cand, said, model="m", digest="d", guardrails_needed=False)
    assert inward["guardrails"] is None and inward["levers_applied"] == 1
    # Same brief, and the one that reached outside scores lower for it.
    assert outward["delegation_score"] < inward["delegation_score"]


def test_unscored_rows_carry_no_score_or_coaching():
    cand = Candidate("t1", False, "s1", "scheduled")
    row = to_row("t1", cand, {**_answers({"goal": 3}), "coaching_tip": "x",
                              "better_prompt": "y", "outcome": "completed"},
                 model="m", digest="d")
    assert row["delegation_score"] is None and row["goal"] is None
    assert row["framework_version"] is None and row["levers_applied"] is None
    assert row["lever_detail"] is None and row["weakest_lever"] is None
    assert row["coaching_tip"] is None and row["better_prompt"] is None
    assert row["schedule_id"] == "s1" and row["outcome"] is None


# --- the per-prompt answers ---------------------------------------------------------
def _inputs(n: int) -> Inputs:
    """``n`` prompts, with the ids a judgement has to land back on."""
    return Inputs(payload={}, prompt_ids=[f"m{i}" for i in range(n)], prompts=[f"p{i}" for i in range(n)])


def test_the_model_is_not_asked_whether_a_task_is_sensitive():
    """It is asked how sure it is, per prompt, and the task-level flag is worked
    out from that — so there is one definition of the threshold, not two."""
    assert "sensitive_info" not in analysis_schema()["properties"]
    assert set(CONFIDENCE_FIELDS) <= set(
        analysis_schema()["properties"]["prompts"]["items"]["properties"]
    )


def test_prompt_judgements_are_matched_on_index_not_position():
    rows = prompt_rows("c1", _inputs(3), {"prompts": [
        {"index": 2, "sentiment": "negative", "category": "ask",
         "name_confidence": 9, "sensitive_confidence": 2, "profanity_confidence": 1},
        {"index": 0, "sentiment": "neutral", "category": "draft",
         "name_confidence": 1, "sensitive_confidence": 1, "profanity_confidence": 1},
    ]}, scored=True)
    # Answered out of order, stored in order, each against its own prompt.
    assert [r["prompt_index"] for r in rows] == [0, 2]
    assert [r["message_id"] for r in rows] == ["m0", "m2"]
    assert rows[1]["sentiment"] == "negative" and rows[1]["name_confidence"] == 9
    # Index 1 was never answered, so it gets no row at all rather than a row
    # of nulls that reads as "we checked and found nothing".
    assert all(r["prompt_index"] != 1 for r in rows)


def test_prompt_judgements_a_model_invented_are_dropped():
    rows = prompt_rows("c1", _inputs(2), {"prompts": [
        {"index": 0, "sentiment": "neutral", "category": "ask"},
        {"index": 0, "sentiment": "negative", "category": "draft"},  # the same prompt twice
        {"index": 7, "sentiment": "neutral", "category": "ask"},     # no such prompt
        {"index": -1, "sentiment": "neutral", "category": "ask"},    # nor this
        {"index": True, "sentiment": "neutral", "category": "ask"},  # True is an int in Python
        {"index": "1", "sentiment": "neutral", "category": "ask"},
        "not an object at all",
    ]}, scored=True)
    # One prompt answered, once: the first answer wins and the rest go.
    assert len(rows) == 1 and rows[0]["prompt_index"] == 0
    assert rows[0]["sentiment"] == "neutral"
    # Nothing was said about the confidences, and that is stored as "not
    # judged" rather than as a 1 meaning "certainly not".
    assert all(rows[0][field] is None for field in CONFIDENCE_FIELDS)


def test_out_of_range_confidences_and_junk_enums_are_refused():
    rows = prompt_rows("c1", _inputs(1), {"prompts": [
        {"index": 0, "sentiment": "furious", "category": "interpretive dance",
         "name_confidence": 99, "sensitive_confidence": 0, "profanity_confidence": "lots"},
    ]}, scored=True)
    r = rows[0]
    assert r["sentiment"] is None and r["category"] is None
    assert (r["name_confidence"], r["sensitive_confidence"]) == (gov.CONFIDENCE_MAX, gov.CONFIDENCE_MIN)
    assert r["profanity_confidence"] is None


def test_a_scheduled_runs_prompts_are_never_judged():
    """Cowork wrote that brief, and flagging a machine for its choice of words
    says nothing about anybody."""
    answered = {"prompts": [{"index": 0, "sentiment": "neutral", "category": "ask"}]}
    assert prompt_rows("c1", _inputs(1), answered, scored=False) == []


def test_sensitive_info_is_derived_from_the_confidences():
    cand = Candidate("t1", True, None, "typed")
    said = {**_answers({"goal": 3}), "outcome": "completed", "sensitive_info": True}

    def flag(prompts):
        return to_row("t1", cand, said, model="m", digest="d", prompts=prompts)["sensitive_info"]

    # The model saying so carries no weight: it is not asked, so nothing reads it.
    assert flag([]) is False
    assert flag([{"sensitive_confidence": gov.FLAG_THRESHOLD - 1}]) is False
    assert flag([{"sensitive_confidence": gov.FLAG_THRESHOLD}]) is True
    # One prompt over the line is enough for the task, and an unjudged prompt
    # is never counted as a clean one.
    assert flag([{"sensitive_confidence": 1}, {"sensitive_confidence": 10}]) is True
    assert flag([{"sensitive_confidence": None}]) is False


def test_split_modes_second_answer_is_folded_in_by_index():
    first = {"summary": "A summary.", "prompts": [
        {"index": 0, "sentiment": "neutral", "category": "draft"},
        {"index": 1, "sentiment": "negative", "category": "ask"},
    ]}
    second = {"prompts": [
        {"index": 1, "name_confidence": 8, "sensitive_confidence": 9, "profanity_confidence": 1},
        {"index": 0, "name_confidence": 1, "sensitive_confidence": 1, "profanity_confidence": 1},
        {"index": 4, "name_confidence": 10, "sensitive_confidence": 10, "profanity_confidence": 10},
    ]}
    merged = merge_governance(first, second)
    assert merged["summary"] == "A summary."  # the rest of the judgement is untouched
    # The first answer decides which prompts exist, so index 4 has nothing
    # behind it and is dropped rather than given a row.
    assert [p["index"] for p in merged["prompts"]] == [0, 1]
    # Matched on index, not on the order the second call happened to answer in.
    assert merged["prompts"][1]["sensitive_confidence"] == 9
    assert merged["prompts"][1]["category"] == "ask"  # and the judgement half survives


# --- which tasks are sent -----------------------------------------------------------
async def test_candidates_score_typed_work_and_classify_one_run_per_schedule(session):
    await _ready(session)
    cands = {c.conversation_id: c for c in await candidates(session)}
    # The setup and the typed task are the people's own words.
    assert cands["setup"].scored and cands["typed"].scored
    # 30 hourly runs and 5 weekday runs: one representative each, newest first.
    runs = [c for c in cands.values() if c.kind == "scheduled"]
    assert len(runs) == 2 and not any(c.scored for c in runs)
    assert "h29" in cands and "w9" in cands and "h0" not in cands


async def test_test_activity_is_never_sent(session):
    await _seed(session)
    cfg = await session.get(AppConfig, 1)
    cfg.exclusion_phrases = ["board paper"]
    await session.commit()
    await derive_all(session, now=NOW)
    assert "typed" not in {c.conversation_id for c in await candidates(session)}


# --- the per-person-per-week sample (docs/consolidation.md -> Collection and
# analysis volume: what gets analysed is everything, or a sample newest first,
# with Cowork tasks always analysed) -------------------------------------------
def _cand(cid: str, user_id: str, started_at: datetime | None, *, always_analysed: bool = False) -> Candidate:
    return Candidate(cid, True, None, "typed", user_id=user_id, started_at=started_at, always_analysed=always_analysed)


def test_sample_per_person_per_week_caps_each_bucket():
    week = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)  # a Monday
    cands = [
        _cand("c3", "alice", week + timedelta(hours=3)),
        _cand("c2", "alice", week + timedelta(hours=2)),
        _cand("c1", "alice", week + timedelta(hours=1)),
    ]
    kept = sample_per_person_per_week(cands, 2)
    # Newest first, and only two of the three fit under the cap.
    assert [c.conversation_id for c in kept] == ["c3", "c2"]


def test_sample_per_person_per_week_always_analysed_never_spends_a_slot():
    week = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
    cands = [
        _cand("cowork", "alice", week, always_analysed=True),
        _cand("c2", "alice", week + timedelta(hours=2)),
        _cand("c1", "alice", week + timedelta(hours=1)),
    ]
    kept = sample_per_person_per_week(cands, 1)
    # The always-analysed one is free; the cap of 1 still lets one more through.
    assert {c.conversation_id for c in kept} == {"cowork", "c2"}


def test_sample_per_person_per_week_keeps_a_candidate_with_no_start_time():
    mystery = _cand("mystery", "alice", None)
    assert sample_per_person_per_week([mystery], 1) == [mystery]


def test_sample_per_person_per_week_preserves_newest_first_order():
    week1 = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
    week2 = week1 + timedelta(days=7)
    cands = [
        _cand("w2b", "alice", week2 + timedelta(hours=2)),
        _cand("w2a", "alice", week2 + timedelta(hours=1)),
        _cand("w1b", "alice", week1 + timedelta(hours=2)),
        _cand("w1a", "alice", week1 + timedelta(hours=1)),
    ]
    kept = sample_per_person_per_week(cands, 10)
    assert [c.conversation_id for c in kept] == ["w2b", "w2a", "w1b", "w1a"]


# --- only what a person typed is judged -----------------------------------------
async def test_build_inputs_drops_system_origin_prompts_and_keeps_typed_ones(session):
    start = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
    session.add_all([
        Message(conversation_id="mix", message_id="mix-0", user_id="alice", kind="prompt",
                created_at=start, text="A schedule fired.", text_length=16, word_count=3,
                prompt_origin=ORIGIN_SYSTEM),
        Message(conversation_id="mix", message_id="mix-1", user_id="alice", kind="prompt",
                created_at=start + timedelta(minutes=1), text="Please also check the budget.",
                text_length=30, word_count=5),
    ])
    await session.commit()
    inputs = (await build_inputs(session, [Candidate("mix", True, None, "typed")]))["mix"]
    # Only the words the person typed become the brief sent for judgement.
    assert inputs.payload["brief"] == "Please also check the budget."
    assert inputs.prompt_ids == ["mix-1"]
    assert "A schedule fired." not in json.dumps(inputs.payload)
    # There is no reply row to leave out of the payload, because the database
    # will not hold one: a third message of kind "response" here is refused by
    # ``ck_messages_prompt_only`` (``tests/test_migration_0033.py``).


async def test_a_scored_candidate_with_nothing_typed_is_skipped_and_counted(session):
    await _seed(session)
    await _task(session, "allsystem", "alice", NOW - timedelta(days=1), "A schedule fired.")
    # Not a person's own words: stamp it the way a system-raised prompt would
    # be, same as worker.transforms does for one it recognises as such.
    msg = await session.get(Message, ("allsystem", "allsystem-p"))
    msg.prompt_origin = ORIGIN_SYSTEM
    await session.commit()
    await derive_all(session, now=NOW)

    cands = {c.conversation_id: c for c in await candidates(session)}
    assert cands["allsystem"].scored  # a standalone task, not a schedule run

    stats = await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    assert stats["not_typed"] == 1
    # The fixture's four real candidates (including the unscored schedule
    # representatives, which are sent regardless of what their own prompts
    # look like) are unaffected.
    assert stats["analysed"] == 4
    assert await session.get(ConversationAnalysis, "allsystem") is None

    # And it must not sit in the awaiting count for ever. Nothing about this
    # conversation will ever change to make it eligible, so counting it as still
    # owed would leave the coverage line saying the scores are partial long after
    # the work had finished — a banner that is always on is a banner nobody
    # reads.
    r = await metrics.analysis_report(session, f=TaskFilter())
    assert r["pending"] == 0
    assert r["coverage"]["awaiting"] == 0
    assert r["coverage"]["complete"] is True


# --- the run ------------------------------------------------------------------------
async def test_run_analyses_then_skips_unchanged_tasks(session):
    await _ready(session)
    fake = FakeProvider()
    first = await run_analysis(SessionLocal, provider=fake, model="m")
    assert first["analysed"] == 4 and first["failed"] == 0
    # The model sees the brief, the later prompts, and the audit record of what
    # ran. Nothing Cowork said: no final answer, and no time measured from the
    # gaps between its replies.
    typed = next(p for p in fake.calls if p["brief"].startswith("Draft the board paper"))
    assert typed["scored"] is True
    assert typed["audit"]["approvals"]
    for gone in ("final_answer", "working_minutes", "waiting_minutes"):
        assert gone not in typed, gone
    # The person typed again three hours later, and that prompt goes as their
    # own words with nothing paired to it: the question Cowork asked in between
    # was Cowork's wording and is not kept.
    assert typed["follow_ups"] == [{"index": 1, "typed": "Any update on the board paper?"}]

    again = await run_analysis(SessionLocal, provider=fake, model="m")
    assert again["analysed"] == 0 and again["unchanged"] == 4
    forced = await run_analysis(SessionLocal, provider=fake, model="m", force=True)
    assert forced["analysed"] == 4
    # A different deployment is a different judgement, so it re-sends.
    other = await run_analysis(SessionLocal, provider=fake, model="other")
    assert other["analysed"] == 4


async def test_a_new_follow_up_resends_only_that_task(session):
    await _ready(session)
    fake = FakeProvider()
    await run_analysis(SessionLocal, provider=fake, model="m")
    await _task(session, "typed2", "alice", NOW - timedelta(days=1), "A brand new brief.")
    await session.commit()
    await derive_all(session, now=NOW)
    stats = await run_analysis(SessionLocal, provider=fake, model="m")
    assert stats["analysed"] == 1 and stats["unchanged"] == 4


async def test_failures_are_isolated_and_never_overwrite_a_good_analysis(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    stats = await run_analysis(
        SessionLocal, provider=FakeProvider(fail_on=("board paper",)), model="m", force=True
    )
    assert stats["failed"] == 1 and stats["analysed"] == 3
    row = await session.get(ConversationAnalysis, "typed")
    await session.refresh(row)
    assert row.status == "ok" and row.delegation_score is not None


async def test_every_call_failing_fails_the_job(session):
    await _ready(session)
    stats = await run_analysis(SessionLocal, provider=FakeProvider(fail_on=("",)), model="m")
    # The recorded error names the exception's type and not the provider's own
    # wording, which can quote what we sent or what came back
    # (``docs/specs/prompts-only-retention.md``).
    assert stats["analysed"] == 0
    assert stats["error"] == "Every analysis call failed: RuntimeError"
    job = (await session.execute(select(JobRun).where(JobRun.job_name == "analysis"))).scalar_one()
    assert job.status == "failed"
    # A first-time failure is recorded, so the task shows why it isn't analysed.
    assert (await session.get(ConversationAnalysis, "typed")).status == "failed"


async def test_the_per_run_cap_defers_the_rest(session):
    await _ready(session)
    stats = await run_analysis(SessionLocal, provider=FakeProvider(), model="m", max_tasks=1)
    assert stats["analysed"] == 1 and stats["deferred"] == 3
    stats = await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    assert stats["analysed"] == 3 and stats["unchanged"] == 1


async def test_the_plan_does_not_depend_on_how_it_is_chunked(session, monkeypatch):
    """Planning works a chunk at a time for memory, and the answer must not know.

    Nothing about a conversation can be decided without first building the
    model-facing input for it, because the hash that says whether the stored
    answer is still current is a hash of that input. So the planner used to
    build every candidate's input and then keep a few hundred of them: 1.7 GB
    of planning in order to send 300 tasks, on a tenant whose backlog made
    every conversation a candidate (issue #94). Now each chunk is built,
    decided, and dropped.

    That trade is only safe if the chunking is invisible in the answer, and
    this is what pins it. The same world, planned at chunk sizes 1, 2, 3 and
    larger than the whole candidate list, has to produce the identical work
    list **in the identical order**, the identical deferred, not-typed and
    gated results, the identical schedule representatives, and the identical
    count of conversations skipped as already current.

    Run at four per-run caps, because the cap is now applied as the loop goes
    rather than by slicing the finished list: a cap reached in the middle of a
    chunk and a cap reached exactly on a chunk boundary are different paths
    through the same arithmetic, and at these sizes both happen.
    """
    await _seed(session)
    # Two candidates that leave by different doors, so every branch of the
    # planner's ladder is crossed by a chunk boundary at one size or another:
    # one scored task with nothing a person typed (counted, never sent), and
    # one brief in a writing system the scoring is not proven in (held back
    # from scoring, never sent).
    await _task(session, "allsystem", "alice", NOW - timedelta(days=1), "A schedule fired.")
    (await session.get(Message, ("allsystem", "allsystem-p"))).prompt_origin = ORIGIN_SYSTEM
    await _task(session, "japanese", "bob", NOW - timedelta(days=1),
                "来週の会議の議題をまとめてください。")
    await session.commit()
    await derive_all(session, now=NOW)

    real_in_chunks = analysis.in_chunks

    async def plan(chunk_size: int, cap: int | None):
        monkeypatch.setattr(
            analysis, "in_chunks",
            lambda values, size=None: real_in_chunks(values, chunk_size),
        )
        # A module-level counter, so it is zeroed rather than compared across
        # runs that have already added to it.
        analysis._progress.skipped = 0
        p = await analysis._plan(session, "m", force=False, max_tasks=cap)
        return (
            [j.cand.conversation_id for j in p.todo],
            p.candidate_count,
            p.schedule_reps,
            p.deferred,
            p.not_typed,
            [g["conversation_id"] for g in p.gated],
            analysis._progress.skipped,
        )

    for cap in (1, 2, 3, None):
        one_at_a_time = await plan(1, cap)
        for chunk_size in (2, 3, 4, 50):
            assert await plan(chunk_size, cap) == one_at_a_time, (cap, chunk_size)

    # And it is the right answer rather than merely a consistent one: six
    # candidates, four of them work to send, the system-raised brief counted as
    # nobody's words, the Japanese brief held back, and each of the two
    # schedules named by its newest run.
    todo, total, reps, deferred, not_typed, gated, skipped = await plan(2, None)
    assert total == 6
    assert sorted(todo) == ["h29", "setup", "typed", "w9"]
    assert deferred == 0 and not_typed == 1 and gated == ["japanese"]
    assert skipped == 0
    assert set(reps.values()) == {"h29", "w9"}

    # The cap is the only thing that moves when it is lowered: the same four
    # are owed, one is taken and the other three are counted.
    capped_todo, capped_total, capped_reps, capped_deferred, *_ = await plan(3, 1)
    assert capped_todo == todo[:1] and capped_deferred == 3
    # A schedule is superseded by its newest run whether or not this run had
    # room to analyse it, so the per-run cap must not touch either of these.
    # They are now worked out inside the loop the cap also lives in, which is
    # the one place that could quietly start depending on it.
    assert capped_reps == reps and capped_total == total


# --- back-pressure, not failure (docs/consolidation.md -> Collection and
# analysis volume: there is no cost ceiling; a rate limit leaves a backlog
# instead of failing the run) ---------------------------------------------------
async def test_a_rate_limited_run_is_throttled_not_failed_and_the_backlog_is_replanned(session):
    await _ready(session)
    stats = await run_analysis(SessionLocal, provider=FakeProvider(rate_limit_on=("",)), model="m")
    assert stats["analysed"] == 0 and stats["failed"] == 0
    assert stats["backlog"] == 4
    job = (await session.execute(select(JobRun).where(JobRun.job_name == "analysis"))).scalar_one()
    await session.refresh(job)
    assert job.status == "throttled"
    # Nothing is written against a held-back conversation: a row here would
    # claim it was analysed and failed when it was never sent.
    for conversation_id in ("setup", "typed", "h29", "w9"):
        assert await session.get(ConversationAnalysis, conversation_id) is None

    # The deployment has quota again: the next run re-plans the backlog
    # (newest first) because those conversations still have no analysis row.
    again = await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    assert again["analysed"] == 4 and again["backlog"] == 0
    for conversation_id in ("setup", "typed", "h29", "w9"):
        row = await session.get(ConversationAnalysis, conversation_id, populate_existing=True)
        assert row is not None and row.status == "ok"


async def test_a_genuine_error_run_fails_rather_than_throttles(session):
    await _ready(session)
    stats = await run_analysis(SessionLocal, provider=FakeProvider(fail_on=("",)), model="m")
    assert stats["analysed"] == 0 and stats["failed"] == 4 and stats["backlog"] == 0
    job = (await session.execute(select(JobRun).where(JobRun.job_name == "analysis"))).scalar_one()
    await session.refresh(job)
    assert job.status == "failed"


async def _thread(s, conversation_id: str, prompts: list[str]) -> None:
    """The prompts somebody typed, in order, and nothing around them.

    :func:`build_inputs` reads the messages, so a bare thread is all it takes to
    test what the judge is told. Prompts only: a reply was never going to be
    sent to the judge and now cannot even be stored, so a timeline of kinds has
    nothing left to say (``ck_messages_prompt_only``).
    """
    start = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
    s.add_all(
        Message(
            conversation_id=conversation_id, message_id=f"{conversation_id}-{i}", user_id="alice",
            kind="prompt", created_at=start + timedelta(minutes=i), text=text,
            text_length=len(text or ""), word_count=len((text or "").split()),
        )
        for i, text in enumerate(prompts)
    )
    await s.commit()


async def test_each_follow_up_goes_as_the_person_typed_it_and_nothing_else(session):
    """A later prompt is sent on its own, with no question paired to it.

    It used to carry the question Cowork had asked in between — "cowork_asked",
    "you_replied" — which was the clearest evidence a brief was not actionable
    and is also Cowork's own wording. None of it is stored, so what is left is
    that the person typed again, and the judge prompt is explicit that typing
    again is not a fault in the brief by itself.
    """
    await _thread(session, "qa", [
        "Draft the quarterly update.",
        "This one — July to September.",
    ])
    inputs = (await build_inputs(session, [Candidate("qa", True, None, "typed")]))["qa"]
    payload = inputs.payload
    assert payload["brief"] == "Draft the quarterly update."
    assert payload["follow_ups"] == [{"index": 1, "typed": "This one — July to September."}]
    # No answer, and no key where one used to be: a reader of the payload
    # cannot tell what Cowork said, because nothing here knows.
    assert "final_answer" not in payload
    assert "cowork_asked" not in json.dumps(payload)
    # index 1 means that message, which is where its judgement lands.
    assert inputs.prompt_ids == ["qa-0", "qa-1"]
    assert inputs.prompts[1] == "This one — July to September."


async def test_a_brief_typed_once_is_sent_with_no_follow_ups(session):
    await _thread(session, "clean", [
        "Draft the quarterly update, three pages, from the finance folder.",
    ])
    inputs = (await build_inputs(session, [Candidate("clean", True, None, "typed")]))["clean"]
    assert inputs.payload["follow_ups"] == []
    assert inputs.prompt_ids == ["clean-0"]


# --- the second judge: Copilot Chat (docs/specs/phase-7-every-app.md) -----------
#: What the Cowork judge prompt hashes to, with the governance questions and
#: without. Pinned rather than derived, deliberately: the prompt is part of
#: every stored analysis's input hash, so one changed character re-sends every
#: Cowork task in every tenant and bills for answers already paid for. Phase 7
#: widened the analysis to every Copilot app without touching a byte of it.
COWORK_PROMPT_DIGESTS = {True: "962b0dd53ddde2f0", False: "31c0fc986bec287d"}


def _digest(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()[:16]


def test_the_cowork_judge_prompt_is_byte_for_byte_what_it_was():
    for governance, expected in COWORK_PROMPT_DIGESTS.items():
        got = _digest(analysis.system_prompt("cowork", governance=governance))
        assert got == expected, (
            "the Cowork judge prompt changed, which re-analyses every Cowork task "
            "in every tenant at model cost. If that is genuinely what you meant, "
            "bump PROMPT_VERSIONS['cowork'] and this digest together."
        )
    # Which is exactly what prompts-only did: the prompt lost its outcome
    # question and gained the paragraph saying a repeated request is not proof
    # Copilot failed, so both digests moved and PROMPT_VERSIONS['cowork'] moved
    # with them to "bq-3-prompts-only".


def test_the_chat_judge_is_never_shown_the_cowork_wording():
    """A chat prompt judged against the Cowork prompt would be marked down for
    lacking a deliverable, guardrails and a finish line it was never meant to
    have — and told to look for clarifying questions and an audit record that
    Copilot Chat does not produce."""
    prompt = analysis.system_prompt("chat").lower()
    for phrase in ("cowork", "clarifying question", "audit log"):
        assert phrase not in prompt, phrase
    # It names what it is actually looking at instead.
    assert "microsoft copilot" in prompt


def test_split_modes_second_call_names_the_right_assistant_too():
    """``split`` mode asks for the governance flags in a second call with its
    own prompt, and that one is reached for every scored conversation — so a
    chat prompt would have been told to ignore "what Cowork answered" about a
    conversation Cowork had nothing to do with. The Cowork rendering is
    unchanged; this prompt is not part of any input hash, so only the wording
    matters."""
    assert "cowork" not in analysis.governance_prompt("chat").lower()
    assert "never what Cowork answered" in analysis.governance_prompt("cowork")
    assert analysis.GOVERNANCE_PROMPT == analysis.GOVERNANCE_PROMPTS["cowork"]
    assert set(analysis.GOVERNANCE_PROMPTS) == set(analysis.MODES)


def test_the_chat_schema_offers_the_chat_levers_and_no_outcome():
    schema = analysis_schema("chat")
    assert set(bq.CHAT_LEVERS) <= set(schema["properties"])
    for lever in set(LEVERS) - set(bq.CHAT_LEVERS):
        assert lever not in schema["properties"], lever
    # Nothing ran, so there is no outcome to measure — and a field the schema
    # offers is a field the model fills in, which would put an invented outcome
    # on the same chart as a measured one.
    assert "outcome" not in schema["properties"]
    assert "outcome_reason" not in schema["properties"]
    assert set(schema["required"]) == set(schema["properties"])


def test_a_chat_brief_is_scored_out_of_the_levers_it_can_have():
    cand = Candidate("c1", True, None, "typed", mode="chat", app="Copilot Chat")
    said = {lever: lever_answer(bq.MAX_RATING) for lever in bq.CHAT_LEVERS}
    row = to_row(
        "c1", cand,
        # The outcome is volunteered anyway, to prove nothing reads it.
        {**said, "outcome": "completed", "outcome_reason": "It went well."},
        model="m", digest="d", mode="chat", brief="What is our leave policy?",
    )
    # Full marks on every lever that can apply is full marks: the three Cowork
    # levers are stored as "did not apply", and the score is not held down by
    # the absence of levers a chat prompt could not have had.
    assert row["delegation_score"] == 10
    assert row["levers_applied"] == len(bq.CHAT_LEVERS)
    assert row["deliverable"] is None and row["guardrails"] is None
    assert row["done_criteria"] is None
    assert row["outcome"] is None and row["outcome_reason"] is None


async def test_the_chat_payload_carries_only_what_the_chat_judge_can_use(session):
    """Every key costs tokens on every conversation in the tenant, so the chat
    payload sends nothing the chat judge has no use for: no ``guardrails_needed``
    (not a chat lever), no audit record (Copilot Chat produces none) and no run
    times (nothing ran).

    And since prompts-only, no ``final_answer`` either, in either mode. The key
    set is the whole assertion: a key that is absent cannot be quietly filled
    with a fabricated value later.
    """
    await _thread(session, "chat", [
        "What is our leave policy?",
        "Australia.",
    ])
    cand = Candidate("chat", True, None, "typed", mode="chat", app="Copilot Chat")
    payload = (await build_inputs(session, [cand]))["chat"].payload
    assert set(payload) == {"scored", "app", "how_it_started", "brief", "follow_ups"}
    assert payload["app"] == "Copilot Chat"
    assert payload["brief"] == "What is our leave policy?"
    # What the person typed next, and nothing about what Copilot said in
    # between — which is not stored, so the payload cannot allude to it.
    assert payload["follow_ups"] == [{"index": 1, "typed": "Australia."}]


def test_the_two_judges_hash_apart_so_editing_one_resends_only_it():
    """The prompt version is per mode, which is what lets the chat prompt be
    edited without re-billing a tenant for its Cowork history."""
    payload = {"scored": True, "brief": "Do the thing."}
    assert analysis.input_hash(payload, "m", "cowork") != analysis.input_hash(payload, "m", "chat")
    # And the Cowork hash is still the default, so nothing that called it
    # without a mode changed what it stored.
    assert analysis.input_hash(payload, "m") == analysis.input_hash(payload, "m", "cowork")


async def test_merged_mode_is_one_call_per_task(session):
    await _ready(session)
    fake = FakeProvider()
    stats = await run_analysis(SessionLocal, provider=fake, model="m")
    assert stats["analysis_mode"] == "merged"
    assert len(fake.calls) == 4 and stats["analysed"] == 4
    # Alice typed two — her brief and the chase-up three hours later — and Bob
    # typed the one that set his schedule up. The two scheduled runs typed none.
    assert stats["prompts_judged"] == 3


async def test_split_mode_asks_for_the_governance_flags_in_a_second_call(session):
    await _ready(session)
    fake = FakeProvider()
    stats = await run_analysis(SessionLocal, provider=fake, model="m", analysis_mode="split")
    assert stats["analysis_mode"] == "split" and stats["analysed"] == 4
    # A governance payload is the prompts and nothing else: four judgements
    # plus one extra call for each of the two tasks with a typed prompt.
    governance = [c for c in fake.calls if "brief" not in c]
    assert len(governance) == 2 and len(fake.calls) == 6
    assert governance[0]["prompts"][0]["index"] == 0
    # And the second answer lands on the right rows, same as in merged mode.
    assert stats["prompts_judged"] == 3
    judged = (await session.execute(select(MessageAnalysis))).scalars().all()
    assert {j.conversation_id for j in judged} == {"setup", "typed"}
    assert all(j.name_confidence == 1 and j.category == "draft" for j in judged)


async def test_switching_the_mode_does_not_re_judge_the_tenant(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m", analysis_mode="split")
    stats = await run_analysis(SessionLocal, provider=FakeProvider(), model="m", analysis_mode="merged")
    # Both modes answer the same fields, so the mode is deliberately not part
    # of the input hash: changing it must not re-send every task at model cost.
    assert stats["analysed"] == 0 and stats["unchanged"] == 4


async def test_re_analysis_replaces_the_prompt_judgements_it_had(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    # A judgement left over from a run when this task had a second prompt —
    # which happens when the character budget now clips the task shorter.
    session.add(MessageAnalysis(conversation_id="typed", message_id="typed-gone",
                                prompt_index=1, sentiment="negative", category="ask"))
    await session.commit()

    await run_analysis(SessionLocal, provider=FakeProvider(), model="m", force=True)
    rows = (await session.execute(
        select(MessageAnalysis).where(MessageAnalysis.conversation_id == "typed")
    )).scalars().all()
    # Replaced wholesale, so the stale one is gone rather than left on screen
    # looking like a current finding. Alice's brief and her chase-up remain.
    assert [r.message_id for r in rows] == ["typed-p", "typed-x0"]
    # A scheduled run never had any, and still has none.
    assert (await session.execute(
        select(MessageAnalysis).where(MessageAnalysis.conversation_id == "h29")
    )).scalars().all() == []


async def test_without_azure_openai_it_does_not_run(session):
    with pytest.raises(analysis.AnalysisError):
        await run_analysis(SessionLocal)
    assert await analysis.analyse_quietly(SessionLocal, job_name="scheduled-analysis") is None


# --- what the reports show ----------------------------------------------------------
async def test_report_aggregates_scores_levers_and_use_cases(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    r = await metrics.analysis_report(session, f=TaskFilter())
    assert r["analysed"] == 4 and r["scored"] == 2 and r["pending"] == 0
    # Bob's brief needed four levers and scores 8; Alice's sent an email with
    # no limits, so guardrails applied as well and it scores 7.
    assert r["average_score"] == 7.5
    levers = {lv["lever"]: lv for lv in r["levers"]}
    assert levers["context"]["average"] == 1.0 and levers["context"]["weakest"] == 1
    # Only the brief that reached outside needed guardrails, and it had none.
    assert levers["guardrails"]["average"] == 0.0 and levers["guardrails"]["needed_pct"] == 50.0
    # Nothing was ever delivered anywhere, so that lever applied to neither.
    assert levers["deliverable"]["average"] is None and levers["deliverable"]["needed_pct"] == 0
    # How the tasks turned out is answered unavailable, not tallied: the judge
    # decided that by reading Copilot's reply and no reply is stored. Null
    # rather than an empty list and rather than 0.0 — "we have no answer" is a
    # different claim from "none of them completed", and the second one would
    # be a lie about every task in the tenant.
    assert r["outcomes"] is None and r["completed_pct"] is None
    assert r["use_cases"][0]["use_case"] == "Inbox summary"
    assert r["use_cases"][0]["people"] == 2 and r["use_cases"][0]["scheduled"] is True


async def test_the_report_names_the_framework_version_that_scored_it(session):
    """Measured off the rows, never a constant on the page.

    The screens used to carry a hardcoded 1, which would have gone on claiming
    version 1 the day version 2 shipped. The report now reports what the stored
    rows say, which is also what makes "these scores aren't comparable with the
    old ones" a checkable claim rather than a sentence somebody typed.
    """
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    r = await metrics.analysis_report(session, f=TaskFilter())
    assert r["framework_version"] == bq.FRAMEWORK_VERSION
    assert r["framework_versions"] == [bq.FRAMEWORK_VERSION]
    # One person's coaching is labelled with the version that scored *their*
    # briefs, read from their own rows rather than borrowed from the
    # organisation's.
    mine = await metrics.personal_analysis(session, "alice")
    assert mine["scored"] == 1
    assert mine["framework_version"] == bq.FRAMEWORK_VERSION
    assert mine["framework_versions"] == [bq.FRAMEWORK_VERSION]


async def test_a_report_with_nothing_scored_names_no_version_at_all(session):
    """An empty report is a real state, not a missing number.

    A fresh installation, a filter that matches nobody, and a scope holding only
    scheduled runs all reach it. ``None`` is what tells the page to say nothing
    about a version: a version printed over no scores is a claim about scoring
    that never happened.
    """
    fresh = await metrics.analysis_report(session, f=TaskFilter())
    assert fresh["analysed"] == 0
    assert fresh["framework_version"] is None and fresh["framework_versions"] == []

    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    nobody = await metrics.analysis_report(session, f=TaskFilter(users=["nobody"]))
    assert nobody["analysed"] == 0
    assert nobody["framework_version"] is None and nobody["framework_versions"] == []

    # Analysed but unscored, which is the case a count of analysed rows would
    # have got wrong: a schedule's runs are classified and never scored, so
    # ``worker.analysis.to_row`` stamps no version on them and there is none to
    # report even though the report is not empty.
    runs = await metrics.analysis_report(session, f=TaskFilter(kinds=["scheduled"]))
    assert runs["analysed"] > 0 and runs["scored"] == 0
    assert runs["framework_version"] is None and runs["framework_versions"] == []


async def test_a_mixed_version_report_says_so_rather_than_claiming_one(session):
    """A date range can straddle a framework change, and then one number lies.

    Scores are not comparable across versions (``docs/brief-quality.md``), so a
    report covering both has to name both: ``framework_version`` is what the
    scoring is doing now and ``framework_versions`` is what the average above it
    is actually made of.
    """
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    # Both ``analysed_at`` values are written explicitly. The column carries
    # ``onupdate=func.now()``, so touching a row without setting it would stamp
    # every row with the same instant and leave "which is newest" to chance.
    before = await session.get(ConversationAnalysis, "typed")
    before.framework_version = bq.FRAMEWORK_VERSION
    before.analysed_at = NOW - timedelta(days=30)
    after = await session.get(ConversationAnalysis, "setup")
    after.framework_version = bq.FRAMEWORK_VERSION + 1
    after.analysed_at = NOW
    await session.commit()

    r = await metrics.analysis_report(session, f=TaskFilter())
    assert r["scored"] == 2
    assert r["framework_version"] == bq.FRAMEWORK_VERSION + 1
    assert r["framework_versions"] == [bq.FRAMEWORK_VERSION, bq.FRAMEWORK_VERSION + 1]

    # Rolled back: the newest brief in scope is scored under the older version
    # again. The newest one is what the report names, not the biggest number it
    # can find — reporting the highest would name a version nothing is being
    # scored under any more.
    #
    # Both dates move to values neither row holds already. Re-assigning the
    # same instant is not a change the unit of work writes, and ``onupdate``
    # then stamps both rows with one ``now()`` — which makes them equally new
    # and decides this assertion on the tie-break rather than on the date.
    before.framework_version = bq.FRAMEWORK_VERSION + 1
    before.analysed_at = NOW - timedelta(days=10)
    after.framework_version = bq.FRAMEWORK_VERSION
    after.analysed_at = NOW - timedelta(days=1)
    await session.commit()

    rolled = await metrics.analysis_report(session, f=TaskFilter())
    assert rolled["framework_version"] == bq.FRAMEWORK_VERSION
    assert rolled["framework_versions"] == [bq.FRAMEWORK_VERSION, bq.FRAMEWORK_VERSION + 1]


async def test_the_task_detail_carries_the_tone_the_insight_and_the_prompt_flags(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    detail = await metrics.task_detail(session, "typed")
    assert detail["analysis"]["sentiment"] == "neutral"
    assert detail["analysis"]["insight"].startswith("A routine")

    # Both of the prompts Alice typed: her brief and her chase-up. Every
    # message on a task is a prompt now, so "which ones were judged" and "which
    # ones are prompts" are the same question — the old version of this test
    # also checked that Cowork's own messages were left unjudged, and there are
    # none to check (``ck_messages_prompt_only``).
    judged = [m for m in detail["messages"] if m["judgement"]]
    assert len(judged) == 2
    assert [m["kind"] for m in detail["messages"]] == ["prompt", "prompt"]
    j = judged[0]["judgement"]
    assert j["category"] == "draft" and j["sentiment"] == "neutral"
    # 1 out of 10 is the model saying "certainly not", so nothing is flagged —
    # and the figure behind the flag is carried so a reader can see how sure it was.
    assert j["contains_name"] is False and j["confidence"]["name"] == 1
    # A scheduled run's prompts were written by Cowork, not by a person, so
    # none of them are judged — which is not the same claim as "we checked them
    # and found nothing". This is the assertion with teeth: those rows are
    # kind="prompt" too, so only their origin keeps them out.
    runs = await metrics.task_detail(session, "h29")
    assert all(m["judgement"] is None for m in runs["messages"])


async def test_scheduled_runs_borrow_their_schedules_use_case(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    rows = {r["conversation_id"]: r for r in await metrics.tasks_table(session, f=TaskFilter())}
    assert rows["h3"]["use_case"] == "Inbox summary"
    assert rows["h3"]["score"] is None and rows["typed"]["score"] == 7
    detail = await metrics.task_detail(session, "h3")
    assert detail["analysis"]["from_schedule"] is True
    # There is no outcome key at all any more, on any task: it was read from
    # Copilot's reply. Absent rather than null, so nothing downstream can read
    # a missing outcome as a measured one.
    assert "outcome" not in detail["task"]


async def _stale_run_analysis(session, conversation_id: str, rep_id: str) -> None:
    """An earlier run of rep_id's schedule, analysed back when it was the newest."""
    rep = await session.get(ConversationAnalysis, rep_id)
    session.add(ConversationAnalysis(
        conversation_id=conversation_id, status="ok", scored=False, schedule_id=rep.schedule_id, model="m",
        input_hash="old", use_case="Alice's old inbox label", summary="Old text naming Alice.",
        # Marked as judged the old way, which is what a row this age really is:
        # it was written while Copilot's reply was shown to the judge. It used
        # to seed an outcome and a reason here as well — both read from that
        # reply, and neither is written by anything now.
        legacy_basis=analysis.LEGACY_BASIS,
    ))
    await session.commit()


async def test_earlier_runs_of_a_schedule_drop_their_old_analysis(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    await _stale_run_analysis(session, "h3", "h29")

    stats = await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    assert stats["analysed"] == 0 and stats["superseded"] == 1
    assert await session.get(ConversationAnalysis, "h3", populate_existing=True) is None
    detail = await metrics.task_detail(session, "h3")
    assert detail["analysis"]["from_schedule"] is True and detail["analysis"]["summary"] == "A summary."
    # The representative and the scored briefs are untouched.
    assert {"h29", "w9", "setup", "typed"} <= set(
        (await session.execute(select(ConversationAnalysis.conversation_id))).scalars()
    )


async def test_an_old_run_analysis_stays_until_the_schedule_has_a_good_one(session):
    await _ready(session)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    await _stale_run_analysis(session, "h3", "h29")
    rep = await session.get(ConversationAnalysis, "h29")
    rep.status = "failed"
    await session.commit()

    stats = await run_analysis(SessionLocal, provider=FakeProvider(fail_on=("",)), model="m", force=True)
    assert stats["superseded"] == 0
    assert await session.get(ConversationAnalysis, "h3", populate_existing=True) is not None


# --- who sees which coaching --------------------------------------------------------
@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(oid, 'viewer', oid=oid)}"}


async def test_my_coaching_is_mine_and_the_org_report_is_gated(client):
    async with SessionLocal() as s:
        await _ready(s)
    await run_analysis(SessionLocal, provider=FakeProvider(), model="m")
    mine = (await client.get("/metrics/me/analysis?user=bob", headers=_as("alice"))).json()
    assert mine["user_id"] == "alice" and mine["scored"] == 1
    assert {r["conversation_id"] for r in mine["recent"]} == {"typed"}
    # Her one scored brief sent an email and set no limits, so the lever to
    # work on is guardrails rather than anything she merely phrased vaguely.
    assert mine["focus_lever"] == "guardrails" and mine["org_average_score"] == 7.5
    # Organisation-wide analysis and other people's coaching need org access.
    async with SessionLocal() as s:
        (await s.get(AppConfig, 1)).org_view_group_id = "some-group"
        await s.commit()
    assert (await client.get("/metrics/me/analysis", headers=_as("alice"))).status_code == 200
    assert (await client.get("/metrics/analysis", headers=_as("alice"))).status_code == 403
    assert (await client.get("/metrics/personal/bob/analysis", headers=_as("alice"))).status_code == 403
