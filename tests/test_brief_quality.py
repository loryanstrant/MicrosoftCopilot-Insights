"""The brief-quality framework: the arithmetic the model is never asked to do.

``docs/brief-quality.md`` is the specification; these are its teeth. Every
number a page shows about how well somebody briefed Cowork comes out of this
module, so the rules that matter are the ones that stop a score being invented:
the rating is the checks passed in order, the score is arithmetic over the
levers that applied, and the worked examples in the prompt are recomputed here
so they can never drift away from the formula they anchor.
"""
from __future__ import annotations

import pytest

from worker import brief_quality as bq


def _checks(present: bool, specific: bool, actionable: bool) -> dict[str, bool]:
    return {"present": present, "specific": specific, "actionable": actionable}


# --- the rating ---------------------------------------------------------------
def test_rating_counts_the_checks_passed_in_order():
    assert bq.rating(_checks(False, False, False)) == 0
    assert bq.rating(_checks(True, False, False)) == 1
    assert bq.rating(_checks(True, True, False)) == 2
    assert bq.rating(_checks(True, True, True)) == 3


def test_a_contradictory_answer_stops_at_the_first_no():
    # "Not present, but actionable" is the model contradicting itself. The
    # first False is the honest reading, so this is 0, not 1.
    assert bq.rating(_checks(False, True, True)) == 0
    assert bq.rating(_checks(True, False, True)) == 1


def test_a_missing_answer_counts_as_no():
    assert bq.rating({}) == 0


# --- the score ----------------------------------------------------------------
def test_full_marks_on_what_applied_is_ten_and_nothing_at_all_is_one():
    assert bq.brief_score({"goal": 3}) == 10
    assert bq.brief_score({lever: 3 for lever in bq.LEVERS}) == 10
    assert bq.brief_score({"goal": 0}) == 1
    assert bq.brief_score({lever: 0 for lever in bq.LEVERS}) == 1


def test_a_lever_that_did_not_apply_is_left_out_of_both_sums():
    # A one-line question with a clear goal is a ten, because nothing else
    # would have helped. Marking it down for what it did not need would
    # punish brevity, which is the failure mode the framework exists to avoid.
    short = {"goal": 3, **{lever: None for lever in bq.LEVERS[1:]}}
    assert bq.brief_score(short) == 10


def test_goal_is_worth_double():
    # Goal 0 with context 3: 1 + 9 x 3 / 9 = 4.
    assert bq.brief_score({"goal": 0, "context": 3}) == 4
    # The mirror image, context 0 with goal 3, scores far higher on the same
    # two levers: 1 + 9 x 6 / 9 = 7. Excellent background and no idea what to
    # do with it is the worse brief of the two, and the score says so.
    assert bq.brief_score({"goal": 3, "context": 0}) == 7


def test_nothing_applied_means_no_score():
    assert bq.brief_score({}) is None
    assert bq.brief_score({lever: None for lever in bq.LEVERS}) is None


def test_the_specifications_worked_example_reproduces():
    # docs/brief-quality.md: goal 3 and sources 2, nothing else needed.
    # 1 + 9 x (3x2 + 2) / (3x2 + 3) = 9.
    assert bq.brief_score({"goal": 3, "sources": 2}) == 9


def test_levers_applied_counts_only_the_ones_that_did():
    assert bq.levers_applied({"goal": 3, "context": None, "sources": 0}) == 2
    assert bq.levers_applied({lever: None for lever in bq.LEVERS}) == 0


# --- the weakest lever --------------------------------------------------------
def test_the_weakest_lever_is_the_lowest_that_applied():
    assert bq.weakest_lever({"goal": 3, "context": 1, "sources": 2}) == "context"
    assert bq.weakest_lever({"goal": 1, "context": None, "sources": 3}) == "goal"


def test_a_brief_with_nothing_left_to_improve_has_no_weakest_lever():
    assert bq.weakest_lever({"goal": 3, "context": 3}) is None
    assert bq.weakest_lever({}) is None


def test_ties_go_to_the_earliest_lever_so_goal_wins():
    # Goal is worth double, so when it ties for lowest it is the one to fix.
    assert bq.weakest_lever({"goal": 1, "context": 1, "done_criteria": 1}) == "goal"
    assert bq.weakest_lever({"context": 1, "sources": 1}) == "context"


# --- who decides what ---------------------------------------------------------
def test_guardrails_applies_only_when_the_task_reached_outside():
    assert bq.guardrails_apply(approval_actions=[], tool_names=[]) is False
    assert bq.guardrails_apply(
        approval_actions=[], tool_names=["mcp__outlook__ListMessages"]
    ) is False
    assert bq.guardrails_apply(
        approval_actions=["outlook/SendEmailWithAttachments"], tool_names=[]
    ) is True
    assert bq.guardrails_apply(
        approval_actions=[], tool_names=["mcp__teams__PostMessage"]
    ) is True
    # A verb glued to its neighbours still reads: the names arrive in several
    # house styles and none of them are ours to choose.
    assert bq.guardrails_apply(approval_actions=["sharepoint_onedrive/DeleteFile"], tool_names=[]) is True
    assert bq.guardrails_apply(approval_actions=[None], tool_names=[None]) is False


def test_a_word_that_merely_contains_a_verb_does_not_count():
    # "Resend" would be outward; "Resolve" and "Senders" are not, and a
    # substring match would have called both of them sending.
    assert bq.reaches_outside(["mcp__graph__ResolveUser"]) is False
    assert bq.reaches_outside(["mcp__outlook__ListSenders"]) is False


def test_chat_prompts_are_never_judged_on_the_delegation_levers():
    assert bq.levers_for_mode("chat") == ("goal", "context", "sources", "expectation")
    assert bq.levers_for_mode("cowork") == bq.LEVERS
    for lever in ("deliverable", "guardrails", "done_criteria"):
        assert lever not in bq.levers_for_mode("chat")


# --- reading the model's answer -----------------------------------------------
def _answer(*, applies=True, present=True, specific=True, actionable=True):
    return {
        "applies": applies, "reason": "r", "quote": "q", "tip": "t",
        "present": present, "specific": specific, "actionable": actionable,
    }


def test_goal_always_applies_whatever_the_model_said():
    ratings, detail = bq.read_levers({"goal": _answer(applies=False)}, mode="cowork")
    assert ratings["goal"] == 3
    assert detail["goal"]["applies"] is True


def test_the_audit_log_overrules_the_model_on_guardrails():
    answer = {lever: _answer(applies=False, present=False, specific=False, actionable=False)
              for lever in bq.LEVERS}
    ratings, detail = bq.read_levers(answer, mode="cowork", guardrails_needed=True)
    # The task sent something and set no limits, so guardrails applied and
    # scores nothing — which is exactly the coaching worth giving.
    assert ratings["guardrails"] == 0 and detail["guardrails"]["applies"] is True
    ratings, _ = bq.read_levers(answer, mode="cowork", guardrails_needed=False)
    assert ratings["guardrails"] is None


def test_a_lever_that_did_not_apply_keeps_its_reason_but_no_checks_or_tip():
    _, detail = bq.read_levers({"context": _answer(applies=False)}, mode="cowork")
    assert detail["context"]["rating"] is None
    assert detail["context"]["reason"] == "r"
    assert detail["context"]["tip"] == ""
    assert "present" not in detail["context"]


def test_only_the_levers_the_mode_offers_come_back():
    ratings, detail = bq.read_levers({lever: _answer() for lever in bq.LEVERS}, mode="chat")
    assert set(ratings) == set(bq.CHAT_LEVERS) == set(detail)


def test_garbage_from_the_model_is_read_as_a_no_rather_than_crashing():
    ratings, detail = bq.read_levers({"goal": "yes", "context": None}, mode="cowork")
    assert ratings["goal"] == 0 and ratings["context"] is None
    assert detail["goal"]["quote"] == ""


# --- the prompt's anchors -------------------------------------------------------
@pytest.mark.parametrize("brief,ratings,note", bq.EXAMPLES)
def test_every_worked_example_is_scored_by_the_formula(brief, ratings, note):
    """The examples are data, and the prompt prints ``brief_score`` of them.

    This is the gate that keeps them honest: an example whose ratings no
    longer produce a sensible score, or a lever renamed out from under one,
    fails here rather than quietly teaching the model the wrong anchor.
    """
    assert set(ratings) <= set(bq.LEVERS)
    assert "goal" in ratings, "every example must say what it scored the goal"
    assert all(r is None or 0 <= r <= bq.MAX_RATING for r in ratings.values())
    assert bq.brief_score(dict(ratings)) is not None


def test_the_prompt_quotes_the_scores_this_module_calculates():
    guide = bq.judge_guide("cowork")
    for brief, ratings, _note in bq.EXAMPLES:
        assert f"Score {bq.brief_score(dict(ratings))}." in guide


def test_the_chat_guide_hides_the_examples_it_cannot_teach():
    chat = bq.judge_guide("chat")
    for lever in ("deliverable", "guardrails", "done_criteria"):
        assert lever not in chat
    # The Cowork example about not replying to tenders has nothing to teach a
    # chat prompt, so it is not shown one.
    assert "new tenders" not in chat
    assert "How many purchase orders are still open?" in chat
