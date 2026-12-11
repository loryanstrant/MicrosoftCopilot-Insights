"""Frustrated prompts and corrective instructions (``worker.frustration``).

What is pinned here is the refusal to guess. The classifier's whole value is
that "present" means somebody really did complain and "absent" means somebody
really looked — so most of these tests hand it an answer that *claims* a finding
and check that the claim is thrown away when the evidence for it is not there
(``docs/specs/frustrated-prompts.md``).

Copilot's replies are not stored (``docs/specs/prompts-only-retention.md``), so
the corrective question is answered from the person's own earlier prompts and
nothing else. Two things follow, and both are pinned below: a reply that the
cleanup has not reached yet is never put in front of the classifier, and a
corrective finding is never evidence that Copilot failed — all it says is that
the same requirement was typed twice.

No model is called: the provider is a stand-in that answers from the payload it
was handed, so a test can say "the model said present, and it was wrong".
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from shared import language as lang
from shared.copilot_apps import COWORK_APP_CLASS, COWORK_CONVERSATION_TYPE
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    Conversation,
    ConversationAnalysis,
    EntraUser,
    JobRun,
    Message,
    MessageAnalysis,
    PromptFrustration,
)
from worker import frustration as fr
from worker.analysis import run_analysis
from worker.conversations import rebuild_conversations
from worker.derive import derive_all
from worker.frustration import (
    ABSENT,
    NOT_ASSESSABLE,
    PRESENT,
    answer_from_fixture,
    build_target,
    build_targets,
    current_condition,
    input_hash,
    matches_schema,
    run_frustration,
    to_row,
    validate,
)
from worker.transforms import ORIGIN_SYSTEM
from tests.test_analysis import FakeProvider as BriefProvider

T0 = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
NOW = datetime(2026, 10, 13, 4, 0, tzinfo=timezone.utc)

COMPLAINT = "For fuck's sake, Copilot, you ignored my request again."
INVOICE = "This bloody invoice is wrong. Help me check it."
ASK = "Draft the supplier review and exclude the Perth site."
#: Wording Copilot produced. No test stores it: the database refuses a row that
#: is not a prompt, which is pinned below. It appears here only in rows built by
#: hand and handed straight to the window builder — the one place a legacy reply
#: can still turn up on a deployed database between the migration and the
#: cleanup — to prove such a row is skipped rather than read.
LEGACY_REPLY = "Here is the supplier review for all sites."


# --- stand-ins ----------------------------------------------------------------
class FakeJudge:
    """Answers like the classifier's model would, from the payload it is given.

    ``answer`` is handed the wording of the prompt being assessed and returns
    the shape :data:`worker.frustration.SCHEMA` demands, so a test can make the
    model say anything — including something untrue.
    """

    def __init__(self, answer=None, *, fail_on=(), rate_limit_on=()):
        self.calls: list[dict] = []
        self.answer = answer or (lambda text: _answer())
        self.fail_on = fail_on
        self.rate_limit_on = rate_limit_on

    @property
    def prompts(self) -> list[str]:
        return [c["prompt_to_assess"] for c in self.calls]

    async def complete_json(self, *, system, user, schema, schema_name):
        payload = json.loads(user)
        self.calls.append(payload)
        text = payload["prompt_to_assess"]
        if any(f in text for f in self.rate_limit_on):
            # Shaped so shared.llm.looks_rate_limited recognises it, the same
            # way a real Azure OpenAI 429 is recognised.
            raise RuntimeError("429 Too Many Requests: rate limit exceeded")
        if any(f in text for f in self.fail_on):
            raise RuntimeError("deployment not found")
        return self.answer(text)


def _answer(
    *,
    frustration: str = ABSENT,
    quote: str = "",
    correction: str = ABSENT,
    earlier: tuple = (0, ""),
    here: str = "",
) -> dict:
    """A conformant model answer, which is not the same as a true one."""
    return {
        "frustration": {"label": frustration, "quote": quote, "reason": "because"},
        "correction": {
            "label": correction,
            "earlier_prompt": {"turn": earlier[0], "quote": earlier[1]},
            "target": {"quote": here},
            "reason": "because",
        },
    }


def _turn(number: int, text: str, *, truncated: bool = False, at=None):
    """One earlier prompt of theirs, as the classifier is shown it.

    No role: every turn in the context is something the person typed.
    """
    return fr.ContextTurn(
        message_id=f"m{number}",
        text=text,
        truncated=truncated,
        created_at=T0 + timedelta(minutes=number) if at is None else at,
    )


def _target(
    text: str | None,
    turns=(),
    *,
    complete: bool = True,
    truncated: bool = False,
    created_at=None,
):
    turns = list(turns)
    created = T0 + timedelta(hours=1) if created_at is None else created_at
    return fr.Target(
        conversation_id="c",
        message_id="t",
        text=text,
        locale=None,
        context=turns,
        context_complete=complete,
        truncated=truncated,
        created_at=created,
        earlier_request=fr._has_earlier_request(turns, created),
        context_updated_at=None,
        context_message_count=len(turns) + 1,
        payload={},
    )


def _earlier():
    """The earlier request a later prompt could be asking for again."""
    return [_turn(1, ASK)]


# --- the model's answer has to be the shape it was asked for ------------------
def test_an_answer_shaped_like_the_schema_is_accepted():
    assert matches_schema(_answer()) is True
    assert matches_schema(_answer(frustration=PRESENT, quote="x")) is True


def test_an_answer_carrying_anything_extra_is_not_an_answer():
    # Structured output is a request, not a guarantee: a fallback path or a
    # swapped provider can return something nearly right, and nearly right is
    # what does damage.
    answer = _answer()
    answer["frustration"]["confidence"] = 0.9
    assert matches_schema(answer) is False


def test_an_answer_naming_a_copilot_reply_is_not_an_answer():
    """The field the old definition had, and the reason it had to go.

    ``intervening_response`` named the reply that was taken as evidence an
    earlier request had been missed. Nothing stores a reply now, so an answer
    carrying that key came from somewhere that still believes one is shown —
    a cached deployment of the old schema, or a model answering from the old
    wording. Either way it is not an answer about the prompts-only question.
    """
    answer = _answer(correction=PRESENT, earlier=(1, ASK), here="again")
    answer["correction"]["intervening_response"] = {"turn": 2, "quote": LEGACY_REPLY}
    assert matches_schema(answer) is False


def test_an_answer_missing_a_key_is_not_an_answer():
    answer = _answer()
    del answer["correction"]["target"]
    assert matches_schema(answer) is False


def test_a_label_outside_the_three_is_not_an_answer():
    assert matches_schema(_answer(frustration="maybe")) is False


def test_a_turn_number_sent_as_text_or_a_flag_is_not_an_answer():
    answer = _answer(correction=PRESENT, earlier=("1", "x"))
    assert matches_schema(answer) is False
    # True is an int in Python and is not a turn number.
    assert matches_schema(_answer(correction=PRESENT, earlier=(True, "x"))) is False


def test_an_answer_naming_a_message_instead_of_a_turn_is_not_an_answer():
    # The production validator accepts a turn number and nothing else. A case
    # written by hand goes through answer_from_fixture, below.
    answer = _answer(correction=PRESENT)
    answer["correction"]["earlier_prompt"] = {"message_id": "m1", "quote": ASK}
    assert matches_schema(answer) is False


def test_nothing_at_all_is_not_an_answer():
    assert matches_schema(None) is False
    assert matches_schema("present") is False


# --- what cannot be assessed, is not -----------------------------------------
def test_a_prompt_with_no_wording_is_never_given_a_finding():
    """An audit-only record never acquires an invented assessment."""
    verdict = validate(_target(None), _answer(frustration=PRESENT, quote="anything"))
    assert (verdict.frustration, verdict.correction) == (NOT_ASSESSABLE, NOT_ASSESSABLE)
    assert verdict.evidence["unassessable"] == {
        "frustration": "no_wording", "correction": "no_wording",
    }


def test_a_prompt_too_long_to_send_whole_is_not_assessed_on_either_count():
    # The complaint could be in the part that was cut, so a positive and a
    # negative are both claims about a prompt nobody read in full.
    verdict = validate(
        _target(COMPLAINT, truncated=True),
        _answer(frustration=PRESENT, quote="you ignored my request"),
    )
    assert (verdict.frustration, verdict.correction) == (NOT_ASSESSABLE, NOT_ASSESSABLE)
    assert verdict.evidence["unassessable"]["frustration"] == "target_truncated"


def test_an_answer_that_is_not_the_right_shape_counts_as_no_answer():
    verdict = validate(_target(COMPLAINT), {"frustration": {"label": PRESENT}})
    assert (verdict.frustration, verdict.correction) == (NOT_ASSESSABLE, NOT_ASSESSABLE)
    assert verdict.evidence["unassessable"]["correction"] == "no_answer"


# --- frustration --------------------------------------------------------------
def test_a_complaint_quoted_from_the_prompt_stands():
    verdict = validate(
        _target(COMPLAINT, _earlier()),
        _answer(frustration=PRESENT, quote="you ignored my request again"),
    )
    assert verdict.frustration == PRESENT
    assert verdict.evidence["frustration"]["quote"] == "you ignored my request again"
    assert verdict.evidence["frustration"]["basis"] == "quote_in_target"


def test_a_complaint_the_prompt_does_not_contain_is_withheld_not_denied():
    # "We do not know" is the honest answer. Absent would be a finding nobody
    # made, and it would be counted as one.
    verdict = validate(
        _target(INVOICE),
        _answer(frustration=PRESENT, quote="Copilot is useless"),
    )
    assert verdict.frustration == NOT_ASSESSABLE
    assert verdict.evidence["unassessable"]["frustration"] == "unsupported_evidence"
    assert "frustration" not in verdict.evidence


def test_a_quotation_tidied_up_by_the_model_is_not_a_quotation():
    verdict = validate(
        _target(COMPLAINT),
        _answer(frustration=PRESENT, quote="You ignored my request again!"),
    )
    assert verdict.frustration == NOT_ASSESSABLE


def test_an_absent_complaint_in_a_whole_prompt_is_a_finding():
    # Swearing about an invoice is not swearing at Copilot, and the classifier
    # is allowed to say so: this is the half of the spec's example row that
    # stays negative.
    verdict = validate(_target(INVOICE, _earlier()), _answer())
    assert verdict.frustration == ABSENT


# --- corrective instruction ---------------------------------------------------
def test_a_correction_with_the_earlier_request_behind_it_stands():
    verdict = validate(
        _target(COMPLAINT, _earlier()),
        _answer(
            correction=PRESENT,
            earlier=(1, "exclude the Perth site"),
            here="you ignored my request",
        ),
    )
    assert verdict.correction == PRESENT
    evidence = verdict.evidence["correction"]
    assert evidence["earlier_prompt"]["message_id"] == "m1"
    assert evidence["target"]["quote"] == "you ignored my request"
    # The basis names the earlier request and nothing else. It used to name a
    # validated Copilot reply too, and a finding that cited one would be
    # claiming to know something this product no longer stores.
    assert evidence["basis"] == "earlier_request_validated"
    assert "intervening_response" not in evidence


def test_a_correction_is_never_recorded_as_a_failure_of_copilots():
    """The same requirement typed twice, and that is the whole claim.

    Nothing in the evidence says an instruction was not carried out, because
    nothing here can see whether it was. The specification requires this
    finding never to be reported as proof Copilot failed, and the first place
    that has to hold is the record it is published from.
    """
    verdict = validate(
        _target(COMPLAINT, _earlier()),
        _answer(correction=PRESENT, earlier=(1, "exclude the Perth site"),
                here="you ignored my request"),
    )
    assert set(verdict.evidence["correction"]) == {"earlier_prompt", "target", "basis"}
    assert verdict.evidence["context"]["earlier_request"] is True
    # And the two findings stay independent: a correction does not make a
    # complaint, and this answer claimed no complaint.
    assert verdict.frustration == ABSENT


def test_the_person_saying_they_were_ignored_is_not_proof_that_they_were():
    """The spec's own rule, and the reason this is not a keyword search.

    The prompt complains and names no earlier request; the model claims a
    correction and quotes nothing that is there. Both halves are then honest:
    the complaint is present, and whether anything was asked for twice is
    unknown.
    """
    verdict = validate(
        _target(COMPLAINT),
        _answer(
            frustration=PRESENT,
            quote="you ignored my request again",
            correction=PRESENT,
            earlier=(1, ASK),
            here="you ignored my request",
        ),
    )
    assert verdict.frustration == PRESENT
    assert verdict.correction == NOT_ASSESSABLE
    assert verdict.evidence["unassessable"]["correction"] == "unsupported_evidence"


def test_a_correction_resting_on_a_prompt_typed_afterwards_is_not_one():
    # Turn order is a sort; a correction is a claim about the clock. The request
    # being asked for again has to have come first, and a context turn stamped
    # later than the prompt being assessed did not.
    turns = [_turn(1, ASK, at=T0 + timedelta(hours=2))]
    verdict = validate(
        _target(COMPLAINT, turns),
        _answer(
            correction=PRESENT,
            earlier=(1, "exclude the Perth site"),
            here="you ignored my request",
        ),
    )
    assert verdict.correction == NOT_ASSESSABLE


def test_a_correction_resting_on_turns_with_no_known_time_is_not_one():
    turns = [fr.ContextTurn("m1", ASK, False, None)]
    verdict = validate(
        _target(COMPLAINT, turns),
        _answer(
            correction=PRESENT,
            earlier=(1, "exclude the Perth site"),
            here="you ignored my request",
        ),
    )
    assert verdict.correction == NOT_ASSESSABLE


def test_a_correction_resting_on_a_shortened_turn_is_not_one():
    turns = [_turn(1, ASK, truncated=True)]
    verdict = validate(
        _target(COMPLAINT, turns),
        _answer(
            correction=PRESENT,
            earlier=(1, "exclude the Perth site"),
            here="you ignored my request",
        ),
    )
    assert verdict.correction == NOT_ASSESSABLE


def test_a_correction_pointing_at_a_turn_that_was_never_shown_is_not_one():
    verdict = validate(
        _target(COMPLAINT, _earlier()),
        _answer(correction=PRESENT, earlier=(9, ASK), here="you ignored my request"),
    )
    assert verdict.correction == NOT_ASSESSABLE


def test_the_earlier_quote_has_to_come_from_the_earlier_prompt():
    # Quoting the prompt being assessed back as though it were the earlier
    # request would make every complaint its own evidence.
    verdict = validate(
        _target(COMPLAINT, _earlier()),
        _answer(
            correction=PRESENT,
            earlier=(1, "you ignored my request"),
            here="you ignored my request",
        ),
    )
    assert verdict.correction == NOT_ASSESSABLE
    assert verdict.evidence["unassessable"]["correction"] == "unsupported_evidence"


def test_no_earlier_request_at_all_means_not_assessable_rather_than_no():
    """The spec's invoice row: frustration absent, correction not assessable.

    Somebody's first prompt has a complete, empty context — there is nothing
    this prompt could be asking for again, so "no corrective instruction" is not
    a finding anybody made.
    """
    verdict = validate(_target(INVOICE), _answer())
    assert verdict.frustration == ABSENT
    assert verdict.correction == NOT_ASSESSABLE
    assert verdict.evidence["unassessable"]["correction"] == "no_earlier_request"


def test_two_prompts_in_a_row_are_an_earlier_request_now():
    """What changed when the replies went, stated as a test.

    Under the old definition this was not assessable: there was no Copilot reply
    between the two prompts, so nothing had had the chance to ignore anything.
    The question is no longer about anything having been ignored — it is whether
    the same requirement was typed twice — so an earlier prompt of theirs is all
    it takes, and a negative here is a real finding.
    """
    turns = [_turn(1, ASK), _turn(2, "And add the margins.")]
    verdict = validate(_target(INVOICE, turns), _answer())
    assert verdict.correction == ABSENT
    assert "unassessable" not in (verdict.evidence or {})


def test_a_negative_is_withheld_when_the_earlier_prompts_were_not_all_shown():
    verdict = validate(_target(INVOICE, _earlier(), complete=False), _answer())
    assert verdict.correction == NOT_ASSESSABLE
    assert verdict.evidence["unassessable"]["correction"] == "context_incomplete"
    # The complaint question is about this prompt, which was shown whole, so it
    # is still answered: the spec says explicit frustration in a complete
    # current prompt can be assessed even when correction cannot.
    assert verdict.frustration == ABSENT


def test_a_fixture_may_name_a_message_and_still_be_validated_the_same_way():
    target = _target(COMPLAINT, _earlier())
    answer = answer_from_fixture(target, {
        "correction": {
            "label": PRESENT,
            "earlier_prompt": {"message_id": "m1", "quote": "exclude the Perth site"},
            "target": {"quote": "you ignored my request"},
        },
    })
    assert matches_schema(answer) is True
    assert validate(target, answer).correction == PRESENT


def test_a_fixture_naming_a_message_nobody_was_shown_fails_like_any_other():
    target = _target(COMPLAINT, _earlier())
    answer = answer_from_fixture(target, {
        "correction": {
            "label": PRESENT,
            "earlier_prompt": {"message_id": "nowhere", "quote": ASK},
            "target": {"quote": "you ignored my request"},
        },
    })
    assert validate(target, answer).correction == NOT_ASSESSABLE


# --- what the classifier is shown ---------------------------------------------
async def _msgs(s, conversation_id: str, rows, *, owner: str = "alice") -> None:
    """Raw messages, for the cases ``_task`` cannot express."""
    for row in rows:
        s.add(Message(conversation_id=conversation_id, **row))
    await s.flush()
    await rebuild_conversations(s, [conversation_id])
    conversation = await s.get(Conversation, conversation_id)
    if conversation is not None:
        conversation.user_id = owner
    await s.commit()


INGESTED = T0 + timedelta(days=1)


def _m(
    suffix: str,
    kind: str,
    text: str | None,
    minute: int,
    *,
    ingested: datetime | None = INGESTED,
    **extra,
) -> dict:
    """One message row. ``ingested=None`` lets the column's own default write it."""
    row = {
        "message_id": suffix,
        "user_id": extra.pop("user_id", "alice"),
        "kind": kind,
        "created_at": T0 + timedelta(minutes=minute),
        "text": text,
        "text_length": len(text or ""),
        "word_count": len((text or "").split()),
        **extra,
    }
    if ingested is not None:
        row["ingested_at"] = ingested
    return row


async def test_the_context_is_earlier_prompts_only_and_every_prompt_is_a_target(session):
    await _msgs(session, "c1", [
        _m("p1", "prompt", ASK, 0),
        _m("p2", "prompt", COMPLAINT, 2),
        _m("p3", "prompt", "Thanks.", 4),
    ])
    targets = await build_targets(session, ["c1"])
    assert [t.message_id for t in targets] == ["p1", "p2", "p3"]
    # Nothing later than the prompt is ever shown: what came after cannot be
    # evidence about what was asked for before.
    assert targets[0].context == []
    assert [t.message_id for t in targets[1].context] == ["p1"]
    assert [t.message_id for t in targets[2].context] == ["p1", "p2"]
    assert all(t.context_complete for t in targets)
    # The third prompt is somebody's third: past the Brief judge's budget in a
    # long task, and still assessed here.
    assert targets[2].earlier_request is True
    # Somebody's first prompt has nothing before it, and says so.
    assert targets[0].earlier_request is False


async def test_the_store_refuses_a_row_that_is_not_a_prompt(session):
    """The first of the two defences, and the reason the second is a unit test.

    A message is a prompt now: the database itself refuses anything else
    (``ck_messages_prompt_only``), so no test here can seed a reply through the
    collection path even deliberately. The only database that can hold one is a
    deployed PostgreSQL between the migration that adds the constraint and the
    cleanup that empties it, which is where the migration's own tests put one.
    """
    session.add(Message(
        conversation_id="c4", message_id="r1", user_id="alice", kind="response",
        created_at=T0, text=LEGACY_REPLY, text_length=len(LEGACY_REPLY),
        word_count=len(LEGACY_REPLY.split()),
    ))
    with pytest.raises(IntegrityError):
        await session.flush()
    await session.rollback()


def _row(message_id: str, kind: str, text: str | None, minute: int, *, origin=None):
    """One message row as the window builder receives it, built by hand."""
    return fr._Row(
        conversation_id="legacy",
        message_id=message_id,
        user_id="alice",
        tenant_id=None,
        kind=kind,
        text=text,
        prompt_origin=origin,
        locale=None,
        created_at=T0 + timedelta(minutes=minute),
        ingested_at=INGESTED,
    )


def test_a_reply_the_cleanup_has_not_reached_is_never_shown():
    """A legacy response row is skipped, not read and not counted against us.

    Between the migration and the cleanup, a deployed database still holds reply
    rows. None of them may reach this classifier — not in the window, not in the
    payload — and their presence must not make the context look incomplete
    either: the context is the person's own earlier requests, and a reply was
    never one of those.

    Built from rows rather than seeded, because the constraint above means a
    reply cannot be put into a database here at all. These are the rows the
    window builder would be handed if one were there.
    """
    targets = fr._targets_in_partition([
        _row("p1", "prompt", ASK, 0),
        _row("x1", "response", None, 1),
        _row("r1", "response", LEGACY_REPLY, 2),
        _row("p2", "prompt", COMPLAINT, 3),
    ])
    assert [t.message_id for t in targets] == ["p1", "p2"]
    target = targets[-1]
    assert [t.message_id for t in target.context] == ["p1"]
    assert target.context_complete is True
    assert LEGACY_REPLY not in json.dumps(target.payload)
    # And it is still the person's own earlier request behind it.
    assert target.earlier_request is True
    # Skipped by the classifier and still counted by the watermark: a reply
    # arriving or being deleted changes the thread this finding was made about,
    # so the count that notices a removal counts every row in the prefix.
    assert target.context_message_count == 4


async def test_only_the_last_few_prompts_are_shown_and_that_is_declared(session):
    await _msgs(session, "c2", [
        _m(f"p{i}", "prompt", f"Request {i} please.", i * 2) for i in range(10)
    ])
    last = (await build_targets(session, ["c2"]))[-1]
    assert len(last.context) == fr.PRIOR_TURNS
    # Prompts were dropped, so a negative on the corrective question is withheld.
    assert last.context_complete is False
    assert last.payload["earlier_prompts_complete"] is False


async def test_a_prompt_nobody_typed_makes_the_context_incomplete(session):
    await _msgs(session, "c3", [
        _m("p1", "prompt", "Scheduled brief.", 0, prompt_origin=ORIGIN_SYSTEM),
        _m("p2", "prompt", COMPLAINT, 2),
    ])
    targets = await build_targets(session, ["c3"])
    # Not a target of its own: asking whether a schedule was frustrated with
    # Copilot is meaningless.
    assert [t.message_id for t in targets] == ["p2"]
    # And it could have been the request that was repeated, so the context it is
    # missing from is declared incomplete.
    assert targets[0].context_complete is False
    assert targets[0].context == []


async def test_another_accounts_rows_in_one_thread_are_never_read_as_context(session):
    """A legacy conversation id carries neither account nor tenant.

    So one thread can hold rows written under two identities, and reading it as
    one conversation would put one person's wording into another person's
    context — and quote it back on screen.
    """
    await _msgs(session, "c5", [
        _m("p1", "prompt", ASK, 0),
        _m("mp1", "prompt", "Mallory's private request.", 2, user_id="mallory"),
        _m("mp2", "prompt", "Mallory asking again.", 3, user_id="mallory"),
        _m("p2", "prompt", COMPLAINT, 4),
    ], owner="alice")
    targets = await build_targets(session, ["c5"])
    # Only the conversation's owner is assessed at all.
    assert [t.message_id for t in targets] == ["p1", "p2"]
    assert [t.message_id for t in targets[1].context] == ["p1"]
    # And the count behind the freshness watermark counts the owner's rows and
    # only those, so the other account's prompts neither contribute to it nor
    # put this finding back to pending when they change.
    assert targets[1].context_message_count == 2


async def test_a_target_knows_the_watermark_of_the_turns_before_it(session):
    await _msgs(session, "c6", [
        _m("p1", "prompt", ASK, 0),
        _m("p2", "prompt", COMPLAINT, 2) | {"ingested_at": T0 + timedelta(days=3)},
        _m("p3", "prompt", "Reissue it.", 4) | {"ingested_at": T0 + timedelta(days=9)},
    ])
    first = await build_target(session, "c6", "p1")
    second = await build_target(session, "c6", "p2")
    assert first.context_message_count == 1
    assert first.context_updated_at.replace(tzinfo=timezone.utc) == T0 + timedelta(days=1)
    # The last prompt is not in the second one's prefix, so its much later
    # arrival does not make the second prompt's finding look stale.
    assert second.context_message_count == 2
    assert second.context_updated_at.replace(tzinfo=timezone.utc) == T0 + timedelta(days=3)


# --- is a stored finding still about this exchange? ---------------------------
async def _store(session, conversation_id: str, message_id: str) -> None:
    target = await build_target(session, conversation_id, message_id)
    row = to_row(target, validate(target, _answer()), model="m", digest="d")
    session.add(PromptFrustration(**row))
    await session.commit()


async def _is_current(session, message_id: str) -> bool:
    found = (
        await session.execute(
            select(PromptFrustration.message_id).where(
                PromptFrustration.message_id == message_id,
                current_condition(Message, PromptFrustration),
            )
        )
    ).scalars().all()
    return found == [message_id]


async def test_a_finding_is_current_while_the_turns_before_it_have_not_moved(session):
    await _msgs(session, "c7", [
        _m("p1", "prompt", ASK, 0),
        _m("p2", "prompt", COMPLAINT, 2),
    ])
    await _store(session, "c7", "p2")
    assert await _is_current(session, "p2") is True


async def test_an_earlier_turn_arriving_later_makes_the_finding_pending_again(session):
    await _msgs(session, "c8", [
        _m("p1", "prompt", ASK, 0),
        _m("p2", "prompt", COMPLAINT, 2),
    ])
    await _store(session, "c8", "p2")
    # A backfill brings in a prompt that belongs before the assessed one. The
    # finding was made without it, so it is no longer about this exchange.
    session.add(Message(**{"conversation_id": "c8", **_m("p0", "prompt", "And the margins.", 1)}))
    await session.commit()
    assert await _is_current(session, "p2") is False


async def test_a_turn_that_arrives_after_the_prompt_leaves_the_finding_alone(session):
    await _msgs(session, "c9", [
        _m("p1", "prompt", ASK, 0),
        _m("p2", "prompt", COMPLAINT, 2),
    ])
    await _store(session, "c9", "p2")
    session.add(Message(**{"conversation_id": "c9", **_m("p9", "prompt", "Reissue it.", 30)}))
    await session.commit()
    # The context is earlier turns only, so nothing later can invalidate it —
    # otherwise every finding would go stale the moment the task continued.
    assert await _is_current(session, "p2") is True


async def test_a_deleted_turn_makes_the_finding_pending_again(session):
    await _msgs(session, "c10", [
        _m("p1", "prompt", ASK, 0),
        _m("p2", "prompt", COMPLAINT, 2),
    ])
    await _store(session, "c10", "p2")
    await session.execute(
        delete(Message).where(Message.conversation_id == "c10", Message.message_id == "p1")
    )
    await session.commit()
    # No watermark would notice a removal, which is why the row count is half
    # of the pair.
    assert await _is_current(session, "p2") is False


async def test_a_changed_turn_makes_the_finding_pending_again(session):
    await _msgs(session, "c11", [
        _m("p1", "prompt", ASK, 0),
        _m("p2", "prompt", COMPLAINT, 2),
    ])
    await _store(session, "c11", "p2")
    earlier = await session.get(Message, ("c11", "p1"))
    earlier.text = "Draft the supplier review, Perth excluded."
    await session.commit()
    # An ordinary ORM edit moves ``ingested_at`` itself: the stamp is what says
    # this row took on new content, and a finding made from the old wording
    # must not go on publishing as current.
    assert await _is_current(session, "p2") is False


async def test_a_finding_about_a_prompt_that_is_gone_is_not_current(session):
    await _msgs(session, "c12", [_m("p1", "prompt", COMPLAINT, 0)])
    await _store(session, "c12", "p1")
    await session.execute(delete(Message).where(Message.conversation_id == "c12"))
    await session.commit()
    assert await _is_current(session, "p1") is False


async def test_a_finding_about_rows_the_database_timed_itself_is_current(session):
    """One moment, two spellings — and the finding has to survive both.

    A row the collector wrote before this classifier existed carries the time
    the database stamped on it, which SQLite writes without a fractional part;
    the same instant written back through the application carries six digits of
    one. Stored side by side and compared as text, those are unequal, and every
    finding ever made would read as pending with nothing able to fix it.
    """
    await _msgs(session, "c14", [
        _m("p1", "prompt", ASK, 0, ingested=None),
        _m("p2", "prompt", COMPLAINT, 2, ingested=None),
    ])
    stored = (
        await session.execute(select(Message.ingested_at).where(Message.message_id == "p1"))
    ).scalar()
    assert stored is not None
    await _store(session, "c14", "p2")
    assert await _is_current(session, "p2") is True


async def test_a_change_a_fraction_of_a_second_later_is_still_noticed(session):
    # Whatever is done to make the two spellings comparable must not round the
    # clock off to whole seconds, or to milliseconds: a correction arriving
    # inside the same second as the row it replaces would stop invalidating the
    # finding made from the old wording, which is the failure this watermark
    # exists to prevent.
    await _msgs(session, "c15", [
        _m("p1", "prompt", ASK, 0, ingested=INGESTED + timedelta(microseconds=100000)),
        _m("p2", "prompt", COMPLAINT, 2),
    ])
    await _store(session, "c15", "p2")
    assert await _is_current(session, "p2") is True

    earlier = await session.get(Message, ("c15", "p1"))
    earlier.text = ASK + " Also include the margins."
    earlier.ingested_at = INGESTED + timedelta(microseconds=100001)
    await session.commit()
    assert await _is_current(session, "p2") is False


async def test_freshness_says_nothing_about_whether_there_is_a_finding(session):
    """The predicate is freshness only; status is a separate question.

    A report asks both — one to know the finding is about today's exchange, the
    other to know whether there is a finding at all — and mixing them here
    would leave no way to tell which one a page was relying on.
    """
    await _msgs(session, "c13", [_m("p1", "prompt", COMPLAINT, 0)])
    await _store(session, "c13", "p1")
    row = await session.get(PromptFrustration, ("c13", "p1"))
    row.status = "failed"
    row.frustration = None
    row.correction = None
    await session.commit()
    assert await _is_current(session, "p1") is True


# --- the run ------------------------------------------------------------------
SCHEDULED = "Every hour, summarise my new emails."


async def _task(session, conversation_id: str, user: str, start, prompt: str) -> None:
    """One Cowork task: one prompt, and nothing else.

    A task is its prompts now — what Copilot replied is not stored
    (``docs/specs/prompts-only-retention.md``) — so this fixture is deliberately
    its own rather than the derivation tests': those still seed replies until
    that sweep lands, and a reply row cannot be written here at all.

    Collection stamps every message with the app it came from, and only Cowork
    conversations are candidates for analysis, so these carry the same stamp a
    real Cowork task would. The arrival stamp is written rather than left to the
    column's default, so a test can say what else arrived before or after it.
    """
    start = start.astimezone(timezone.utc)
    session.add(Message(
        conversation_id=conversation_id,
        message_id=f"{conversation_id}-p",
        user_id=user,
        kind="prompt",
        created_at=start,
        ingested_at=start + timedelta(minutes=1),
        text=prompt,
        text_length=len(prompt),
        word_count=len(prompt.split()),
        app_class=COWORK_APP_CLASS,
        conversation_type=COWORK_CONVERSATION_TYPE,
    ))
    await session.flush()
    await rebuild_conversations(session, [conversation_id])


async def _tenant(session, conversation_id: str = "fr1", prompt: str = COMPLAINT) -> None:
    """A small fictional tenant: one typed prompt to assess, one schedule to skip.

    The two identical hourly requests become a schedule, so ``h0`` and ``h1``
    are classified as scheduled runs — prompts Cowork wrote rather than prompts
    anybody typed. They are here to be left alone: asking whether a schedule was
    frustrated with Copilot is meaningless.
    """
    session.add(AppConfig(id=1, time_zone="Australia/Sydney"))
    session.add_all([
        EntraUser(user_id="alice", display_name="Alice", department="Finance"),
        EntraUser(user_id="bob", display_name="Bob", department="Legal"),
    ])
    for name, day, minute in (("h0", 5, 34), ("h1", 12, 39)):
        await _task(
            session, name, "bob",
            datetime(2026, 10, day, 7, minute, tzinfo=timezone.utc), SCHEDULED,
        )
    await _task(session, conversation_id, "alice", NOW - timedelta(days=1), prompt)
    await session.commit()
    await derive_all(session, now=NOW)


def _complains(text: str) -> dict:
    if COMPLAINT in text:
        return _answer(frustration=PRESENT, quote="you ignored my request again")
    return _answer()


async def test_nothing_is_assessed_until_the_definition_is_approved(session, monkeypatch):
    """The gate, and what it must leave behind: nothing.

    These two definitions moved when the replies stopped being stored, and the
    version is in every row and every cache key — so a scheduled run would
    otherwise spend a tenant's money re-assessing its whole backlog against
    wording nobody has validated. A hold is not a failure either: no run record
    is written, so Run history shows no red cross for working as designed.
    """
    await _tenant(session)
    fake = FakeJudge(_complains)

    monkeypatch.setattr(fr.settings, "frustration_approved_version", "")
    with pytest.raises(fr.FrustrationError):
        await run_frustration(SessionLocal, provider=fake, model="m")

    # An approval of the definition this one replaced is not an approval of it.
    monkeypatch.setattr(fr.settings, "frustration_approved_version", "frustration-1")
    with pytest.raises(fr.FrustrationError):
        await run_frustration(SessionLocal, provider=fake, model="m")

    # And the caller a collection uses treats it as a skip, not an error.
    assert await fr.frustration_quietly(SessionLocal) is None

    assert fake.calls == []
    assert await session.get(PromptFrustration, ("fr1", "fr1-p")) is None
    runs = (
        await session.execute(select(JobRun).where(JobRun.job_name == "frustration_analysis"))
    ).scalars().all()
    assert runs == []


async def test_a_run_assesses_the_typed_prompts_and_says_what_it_did(session):
    await _tenant(session)
    fake = FakeJudge(_complains)
    stats = await run_frustration(SessionLocal, provider=fake, model="m")

    assert stats["classifier_version"] == "frustration-3"
    assert stats["analysed"] >= 1 and stats["failed"] == 0
    assert stats["backlog"] == 0
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"))
    assert row.status == "ok"
    assert row.frustration == PRESENT
    assert row.evidence["frustration"]["quote"] == "you ignored my request again"
    # Somebody's first prompt: there is nothing it could be asking for again.
    assert row.correction == NOT_ASSESSABLE
    assert row.context_updated_at is not None and row.context_message_count == 1
    # Only prompts somebody typed were assessed. A scheduled run's prompts were
    # written by Cowork, and asking whether a schedule was frustrated with
    # Copilot is meaningless.
    assert COMPLAINT in fake.prompts
    assessed = {
        c for (c,) in (
            await session.execute(select(PromptFrustration.conversation_id).distinct())
        ).all()
    }
    assert "fr1" in assessed
    assert assessed.isdisjoint({"h0", "h1"})


async def test_nothing_copilot_said_is_ever_sent_to_the_classifier(session):
    """The payload is the person's own wording, and only that.

    Checked on the real run rather than on a constructed target, because the
    thing being prevented is text reaching the model through the collection
    path. Every piece of wording sent has to be traceable to a stored prompt:
    the keys are exactly four, and nothing in them is a string the tenant's
    prompts do not contain.
    """
    await _tenant(session)
    fake = FakeJudge(_complains)
    await run_frustration(SessionLocal, provider=fake, model="m")
    assert fake.calls
    typed = {
        text for (text,) in (await session.execute(select(Message.text))).all() if text
    }
    for call in fake.calls:
        assert call["prompt_to_assess"] in typed
        assert all(turn["text"] in typed for turn in call["earlier_prompts"])
        assert set(call) == {
            "earlier_prompts", "earlier_prompts_complete", "prompt_to_assess",
            "prompt_complete",
        }
        for turn in call["earlier_prompts"]:
            assert set(turn) == {"turn", "text"}


async def test_the_second_run_pays_for_nothing_it_has_already_assessed(session):
    await _tenant(session)
    first = await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    again_provider = FakeJudge(_complains)
    again = await run_frustration(SessionLocal, provider=again_provider, model="m")
    assert again_provider.calls == []
    assert again["analysed"] == 0 and again["restamped"] == 0
    assert again["unchanged"] >= first["analysed"]


async def test_a_changed_prompt_is_assessed_again_and_nothing_else_is(session):
    await _tenant(session)
    await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    message = await session.get(Message, ("fr1", "fr1-p"))
    message.text = INVOICE
    await session.commit()

    fake = FakeJudge(_complains)
    stats = await run_frustration(SessionLocal, provider=fake, model="m")
    assert fake.prompts == [INVOICE]
    assert stats["analysed"] == 1
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"), populate_existing=True)
    assert row.frustration == ABSENT


async def test_a_moved_watermark_alone_is_corrected_without_paying_again(session):
    """The exchange moved, the prompt did not: the answer still stands.

    A row in the prefix that the classifier was never shown — here a step Cowork
    raised on the person's behalf — arrives again with its wording unchanged.
    The freshness watermark moves and nothing the model saw does, because when a
    row landed is a clerical record and not part of what was judged. So
    re-sending it would buy the same answer twice. Leaving the stored watermark
    behind would make the finding read as pending for ever instead, because
    nothing would ever re-send it either.
    """
    await _tenant(session)
    start = (await session.get(Message, ("fr1", "fr1-p"))).created_at
    step = "Collecting the supplier records."
    session.add(Message(
        conversation_id="fr1", message_id="fr1-step", user_id="alice", kind="prompt",
        created_at=start - timedelta(minutes=5), text=step, text_length=len(step),
        word_count=len(step.split()), ingested_at=start,
        prompt_origin=ORIGIN_SYSTEM,
        app_class=COWORK_APP_CLASS, conversation_type=COWORK_CONVERSATION_TYPE,
    ))
    await session.commit()

    await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    before = await session.get(PromptFrustration, ("fr1", "fr1-p"))
    analysed_at, digest = before.analysed_at, before.input_hash

    # A re-collection of the step, with the same wording and a newer stamp. It is
    # not a target of its own and was never shown, so this is the one row in the
    # prefix whose arrival can move without anything the model saw moving too.
    step_row = await session.get(Message, ("fr1", "fr1-step"))
    step_row.ingested_at = start + timedelta(hours=1)
    await session.commit()

    fake = FakeJudge(_complains)
    stats = await run_frustration(SessionLocal, provider=fake, model="m")
    assert fake.calls == []
    assert stats["restamped"] == 1 and stats["analysed"] == 0
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"), populate_existing=True)
    assert row.context_message_count == 2
    assert row.frustration == PRESENT
    # Nothing was analysed, so nothing claims to have been.
    assert row.analysed_at == analysed_at and row.input_hash == digest
    assert await _is_current(session, "fr1-p") is True


async def test_a_prompt_too_long_to_send_whole_is_settled_without_a_call(session):
    long_prompt = COMPLAINT + " " + ("Please also include the regional detail. " * 300)
    await _tenant(session, prompt=long_prompt)
    fake = FakeJudge(_complains)
    await run_frustration(SessionLocal, provider=fake, model="m")
    assert all(len(p) <= fr.MAX_TARGET_CHARS for p in fake.prompts)
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"))
    assert (row.frustration, row.correction) == (NOT_ASSESSABLE, NOT_ASSESSABLE)
    assert row.status == "ok"
    assert row.evidence["unassessable"]["frustration"] == "target_truncated"
    # And it cost nothing: the model could not have helped.
    assert all(COMPLAINT not in p for p in fake.prompts)


async def test_a_prompt_in_another_language_is_held_back_and_nothing_is_sent(session):
    japanese = "来週の役員会議の要約を作成して、財務チームに送ってください。"
    await _tenant(session, prompt=japanese)
    fake = FakeJudge(_complains)
    stats = await run_frustration(SessionLocal, provider=fake, model="m")
    assert stats["language_not_validated"] == 1
    assert all(japanese not in p for p in fake.prompts)
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"))
    assert row.status == "language_not_validated"
    assert (row.language, row.language_basis) == ("ja", "script")
    # Not a finding and not an error: nothing went wrong and nothing was judged.
    assert row.frustration is None and row.error is None


async def test_a_corrected_locale_holds_back_a_finding_already_made(session):
    """The wording did not change, so the hash did not either — and yet.

    ``locale`` is the client's own display language and is not part of what the
    model is sent. A re-collection that corrects it therefore leaves the cache
    looking untouched while changing whether this classifier is proven in the
    language the prompt is written in. Decided after the cache, the prompt would
    be counted unchanged and go on publishing its English finding for ever.
    """
    await _tenant(session)
    await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    assert (await session.get(PromptFrustration, ("fr1", "fr1-p"))).frustration == PRESENT

    message = await session.get(Message, ("fr1", "fr1-p"))
    message.locale = "ja-JP"
    await session.commit()

    fake = FakeJudge(_complains)
    stats = await run_frustration(SessionLocal, provider=fake, model="m")
    assert fake.calls == []
    assert stats["language_not_validated"] == 1
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"), populate_existing=True)
    assert row.status == "language_not_validated"
    assert (row.language, row.language_basis) == ("ja", "locale")
    # Cleared, not merely hidden behind the status: a finding left in those
    # columns is one careless query away from being published.
    assert row.frustration is None and row.correction is None and row.evidence is None
    # And it is not left looking unexamined either, which would keep it pending
    # for ever with nothing able to resolve it.
    assert await _is_current(session, "fr1-p") is True

    # Held back for the same reason on the next run, and not rewritten.
    stable = await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    assert "language_not_validated" not in stable
    assert stable["unchanged"] >= 1


async def test_widening_the_proven_languages_reopens_the_gate(session, monkeypatch):
    japanese = "Copilot、また私の指示を無視しましたね。"
    await _tenant(session, prompt=japanese)
    await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    quiet = FakeJudge(_complains)
    await run_frustration(SessionLocal, provider=quiet, model="m")
    assert all(japanese not in p for p in quiet.prompts)

    monkeypatch.setattr(lang, "VALIDATED_LANGUAGES", frozenset({"en", "ja"}))
    stats = await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    assert stats["analysed"] == 1
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"), populate_existing=True)
    assert row.status == "ok"


async def test_a_rate_limit_stops_the_run_and_is_reported_as_work_still_owed(session):
    await _tenant(session)
    await _task(session, "fr2", "alice", NOW - timedelta(days=2), INVOICE)
    await session.commit()
    await derive_all(session, now=NOW)

    stats = await run_frustration(
        SessionLocal,
        provider=FakeJudge(_complains, rate_limit_on=(COMPLAINT,)),
        model="m",
        concurrency=1,
    )
    assert stats["backlog"] >= 1 and stats["waiting_for_quota"] >= 1
    assert stats["failed"] == 0
    # Nothing is written against a prompt that was never assessed: it must not
    # read as "assessed and failed".
    assert await session.get(PromptFrustration, ("fr1", "fr1-p")) is None
    run = (
        await session.execute(select(JobRun).where(JobRun.job_name == "frustration_analysis"))
    ).scalars().all()[-1]
    # Back-pressure is not a failure.
    assert run.status == "throttled"


async def test_a_rate_limit_never_overwrites_a_finding_that_already_stands(session):
    await _tenant(session)
    await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    message = await session.get(Message, ("fr1", "fr1-p"))
    message.text = COMPLAINT + " Again."
    await session.commit()

    await run_frustration(
        SessionLocal,
        provider=FakeJudge(_complains, rate_limit_on=(COMPLAINT,)),
        model="m",
        concurrency=1,
    )
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"), populate_existing=True)
    assert row.status == "ok" and row.frustration == PRESENT


async def test_a_failed_call_never_overwrites_a_finding_that_already_stands(session):
    await _tenant(session)
    await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    message = await session.get(Message, ("fr1", "fr1-p"))
    message.text = COMPLAINT + " Still."
    await session.commit()

    stats = await run_frustration(
        SessionLocal, provider=FakeJudge(_complains, fail_on=(COMPLAINT,)), model="m"
    )
    assert stats["failed"] == 1
    # The error carries the exception's type and not its message: a provider's
    # own wording can quote the content it refused.
    assert stats["first_error"] == "RuntimeError"
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"), populate_existing=True)
    assert row.status == "ok" and row.frustration == PRESENT


async def test_a_failure_on_a_prompt_with_no_finding_yet_is_recorded_as_one(session):
    await _tenant(session)
    stats = await run_frustration(
        SessionLocal, provider=FakeJudge(_complains, fail_on=(COMPLAINT,)), model="m"
    )
    assert stats["failed"] == 1
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"))
    assert row.status == "failed" and row.error == "RuntimeError"
    # No finding is invented, and the cleared hash is what makes the next run
    # plan this prompt again.
    assert row.frustration is None and row.input_hash is None


async def test_the_per_run_cap_leaves_the_rest_as_backlog_rather_than_dropping_it(session):
    await _tenant(session)
    for i in range(3):
        await _task(session, f"cap{i}", "alice", NOW - timedelta(days=3 + i), f"Request {i} please.")
    await session.commit()
    await derive_all(session, now=NOW)

    fake = FakeJudge(_complains)
    stats = await run_frustration(SessionLocal, provider=fake, model="m", max_tasks=2)
    assert len(fake.calls) == 2
    assert stats["deferred"] >= 1 and stats["backlog"] == stats["deferred"]
    # And the next run picks it up, so nothing is lost.
    rest = await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    assert rest["analysed"] >= 1


async def test_a_run_touches_nothing_the_brief_analysis_owns(session):
    await _tenant(session)
    await run_analysis(SessionLocal, provider=BriefProvider(), model="m")
    before = {
        (a.conversation_id, a.input_hash, a.delegation_score, a.status)
        for a in (await session.execute(select(ConversationAnalysis))).scalars()
    }
    prompts_before = len((await session.execute(select(MessageAnalysis))).scalars().all())
    assert before and prompts_before

    await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    session.expire_all()
    after = {
        (a.conversation_id, a.input_hash, a.delegation_score, a.status)
        for a in (await session.execute(select(ConversationAnalysis))).scalars()
    }
    # Its own cache, its own rows, its own run record: a tenant can revisit
    # older prompts for these two findings without re-billing a Brief score.
    assert after == before
    assert len((await session.execute(select(MessageAnalysis))).scalars().all()) == prompts_before


async def test_the_two_analyses_do_not_share_an_input_hash(session):
    await _tenant(session)
    target = await build_target(session, "fr1", "fr1-p")
    digest = input_hash(target, "m")
    rows = (await session.execute(select(ConversationAnalysis.input_hash))).scalars().all()
    assert digest not in rows
    # And the version is mixed in, so bumping the classifier re-sends these
    # findings and nothing else.
    assert input_hash(target, "other-model") != digest


def test_positive_correction_is_withheld_when_context_is_incomplete():
    target = _target(COMPLAINT, _earlier(), complete=False)
    answer = _answer(correction=PRESENT, earlier=(1, ASK), here="you ignored my request")
    assert validate(target, answer).correction == NOT_ASSESSABLE


def test_evidence_time_and_reference_changes_invalidate_the_cache():
    original = _target(COMPLAINT, _earlier())
    original.payload = fr._payload(original.context, original.text, True, False)
    retimed = _target(COMPLAINT, [_turn(1, ASK, at=T0)])
    retimed.payload = original.payload
    assert input_hash(original, "m") != input_hash(retimed, "m")
    replaced = _target(
        COMPLAINT, [fr.ContextTurn("replacement", ASK, False, original.context[0].created_at)]
    )
    replaced.payload = original.payload
    assert input_hash(original, "m") != input_hash(replaced, "m")


async def test_malformed_provider_output_is_retryable_not_a_cached_assessment(session):
    await _tenant(session)
    bad = await run_frustration(SessionLocal, provider=FakeJudge(lambda text: {}), model="m")
    assert bad["failed"] >= 1 and bad["backlog"] >= 1
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"), populate_existing=True)
    assert row.status == "failed" and row.input_hash is None
    retry = FakeJudge(_complains)
    await run_frustration(SessionLocal, provider=retry, model="m")
    assert COMPLAINT in retry.prompts
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"), populate_existing=True)
    assert row.status == "ok" and row.frustration == PRESENT


async def test_malformed_provider_output_does_not_overwrite_a_good_finding(session):
    await _tenant(session)
    await run_frustration(SessionLocal, provider=FakeJudge(_complains), model="m")
    before = await session.get(PromptFrustration, ("fr1", "fr1-p"))
    digest = before.input_hash
    message = await session.get(Message, ("fr1", "fr1-p"))
    message.text = COMPLAINT + " Still waiting."
    await session.commit()
    await run_frustration(SessionLocal, provider=FakeJudge(lambda text: {}), model="m")
    row = await session.get(PromptFrustration, ("fr1", "fr1-p"), populate_existing=True)
    assert row.status == "ok" and row.frustration == PRESENT and row.input_hash == digest
    assert not await _is_current(session, "fr1-p")
