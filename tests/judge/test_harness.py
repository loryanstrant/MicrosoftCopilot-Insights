"""The gates' own tests: is the measuring instrument sound?

A gate is worth nothing unless three things are true, and each is checked here
rather than assumed:

1. **The statistics are right.** Hand-built judgements with answers worked out by
   hand, including the kappa, which is the one figure nobody can eyeball.
2. **The corpus can tell briefs apart.** A hundred briefs that all expect the
   same thing would pass every gate and prove nothing.
3. **Each gate catches the judge it exists to catch, and no other.** Three
   stand-ins are deliberately broken in one way each. A gate that caught all
   three would be measuring a judge's general badness rather than the specific
   fault it is named after, and a gate that caught none would be decoration.

These run in the ordinary test suite, offline, in seconds.
"""
from __future__ import annotations

import json
import re

import pytest

from worker import analysis as wa
from worker import brief_quality as bq

from tests.judge import gates, harness, judges, stats, variants
from tests.judge.corpus import CORPUS, CROSS_LANGUAGE, by_id, by_mode, by_shape


def _run(**scores_and_ratings):
    """A judgement run from ``{brief_id: (score, {lever: rating})}``."""
    return {
        brief_id: {"ratings": ratings, "score": score}
        for brief_id, (score, ratings) in scores_and_ratings.items()
    }


# --- 1. the statistics ----------------------------------------------------------
def test_applicability_agreement_counts_unanimous_cells_only() -> None:
    a = _run(one=(5, {"goal": 2, "context": 1}), two=(5, {"goal": 2, "sources": None}))
    b = _run(one=(5, {"goal": 2, "context": 1}), two=(5, {"goal": 2, "sources": 1}))
    # Three of the four cells agree; "two.sources" went from not-applying to
    # applying, which is the disagreement this figure exists to catch.
    assert stats.applicability_agreement([a, b]) == pytest.approx(0.75)
    assert stats.applicability_agreement([a, a]) == 1.0


def test_rating_agreement_skips_cells_the_runs_disagreed_about_applying() -> None:
    a = _run(one=(5, {"goal": 2, "context": 1, "sources": None}))
    b = _run(one=(5, {"goal": 2, "context": 2, "sources": 1}))
    exact, within_one = stats.rating_agreement([a, b])
    # goal matched, context differed by one, sources is not counted at all: one
    # of two cells exact, both within one.
    assert exact == pytest.approx(0.5)
    assert within_one == 1.0


def test_rating_agreement_is_unanimity_not_a_majority() -> None:
    same = _run(one=(5, {"goal": 3}))
    odd = _run(one=(4, {"goal": 2}))
    exact, _ = stats.rating_agreement([same, same, same, same, odd])
    assert exact == 0.0, "four runs out of five agreeing is not agreement"


def test_score_sd_averages_over_briefs() -> None:
    a = _run(one=(4, {"goal": 1}), two=(7, {"goal": 2}))
    b = _run(one=(6, {"goal": 2}), two=(7, {"goal": 2}))
    # Brief one: population sd of (4, 6) is 1. Brief two: 0. Mean 0.5.
    assert stats.score_sd([a, b]) == pytest.approx(0.5)
    assert stats.worst_score_sd([a, b]) == ("one", pytest.approx(1.0))


def test_weighted_kappa_is_chance_corrected() -> None:
    perfect = _run(one=(1, {"goal": 0}), two=(4, {"goal": 1}), three=(10, {"goal": 3}))
    assert stats.weighted_kappa(perfect, perfect) == pytest.approx(1.0)

    # Worked by hand: two cells, 0 against 3 and 3 against 0. Observed
    # disagreement 1.0, expected 0.5, so kappa is 1 - 1/0.5 = -1.
    swapped = _run(one=(1, {"goal": 0}), two=(10, {"goal": 3}))
    reversed_ = _run(one=(10, {"goal": 3}), two=(1, {"goal": 0}))
    assert stats.weighted_kappa(swapped, reversed_) == pytest.approx(-1.0)

    # Both runs used one rating throughout: nothing to disagree about, and 0.0
    # would read as total disagreement.
    flat = _run(one=(7, {"goal": 2}), two=(7, {"goal": 2}))
    assert stats.weighted_kappa(flat, flat) == 1.0


def test_large_movers_needs_more_than_the_threshold_not_equal_to_it() -> None:
    before = _run(one=(5, {"goal": 1}), two=(5, {"goal": 1}), three=(5, {"goal": 1}), four=(5, {"goal": 1}))
    after = _run(one=(7, {"goal": 2}), two=(8, {"goal": 3}), three=(5, {"goal": 1}), four=(2, {"goal": 0}))
    # one moved exactly 2 (not a mover), two moved 3, three stayed, four moved 3.
    assert stats.large_movers(before, after, by=2) == pytest.approx(0.5)
    assert stats.mean_score_shift(before, after) == pytest.approx((2 + 3 + 0 - 3) / 4)
    assert stats.largest_rise(before, after) == ("two", 3)


def test_mean_scores_and_moves_work_on_averages() -> None:
    first = _run(one=(4, {"goal": 1}))
    second = _run(one=(7, {"goal": 2}))
    assert stats.mean_scores([first, second]) == {"one": pytest.approx(5.5)}
    assert stats.average_move({"one": 5.0}, {"one": 5.5}) == pytest.approx(0.5)
    assert stats.biggest_mean_rise({"one": 5.0}, {"one": 5.5}) == ("one", pytest.approx(0.5))
    # Nothing rose, so there is no biggest rise to name.
    assert stats.biggest_mean_rise({"one": 5.0}, {"one": 4.0}) == (None, 0.0)


def test_settling_several_passes_takes_the_majority_and_invents_nothing() -> None:
    yes = _run(one=(7, {"goal": 2, "context": 1}))
    no = _run(one=(4, {"goal": 2, "context": None}))
    # context applied twice out of three, so it applies; its rating is the middle
    # of the passes that gave one. The score is the mean of the three.
    settled = stats.settled([yes, yes, no])
    assert settled["one"]["ratings"] == {"goal": 2, "context": 1}
    assert settled["one"]["score"] == pytest.approx(6.0)
    # The other way round: two passes out of three said it did not apply.
    assert stats.settled([yes, no, no])["one"]["ratings"]["context"] is None


def test_a_settled_rating_is_always_one_a_pass_actually_gave() -> None:
    low = _run(one=(4, {"goal": 1}))
    high = _run(one=(10, {"goal": 3}))
    # Not 2: the middle of (1, 3, 3) is 3, and no pass said 2.
    assert stats.settled([low, high, high])["one"]["ratings"]["goal"] == 3
    assert stats.settled([low, low, high])["one"]["ratings"]["goal"] == 1


def test_the_wording_movement_figures_are_two_sided() -> None:
    before = {"one": 8.0, "two": 5.0, "three": 6.0}
    after = {"one": 5.5, "two": 5.0, "three": 6.5}
    # A brief marked down for being reworded has failed the gate just as surely
    # as one marked up, so the biggest move is the biggest either way.
    assert stats.biggest_mean_move(before, after) == ("one", pytest.approx(-2.5))
    assert stats.large_mean_movers(before, after, by=2) == pytest.approx(1 / 3)
    assert stats.biggest_mean_move({"one": 5.0}, {"one": 5.0}) == (None, 0.0)


def test_a_missing_judgement_is_left_out_rather_than_treated_as_zero() -> None:
    a = _run(one=(5, {"goal": 1}), two=(5, {"goal": 1}))
    b = _run(one=(5, {"goal": 1}))
    assert stats.score_shifts(a, b) == {"one": 0}
    assert stats.mean_score_shift(a, b) == 0.0


# --- 2. the corpus --------------------------------------------------------------
#: Microsoft's and other vendors' sample-company names. The repo's own rule
#: (``docs/build-plan.md``): the fake tenant is Strant Heavy Industries, and no
#: client, employer or stock demo company appears anywhere.
#:
#: This check only covers the ~100 briefs in ``tests/judge/corpus.py``.
#: ``tests/test_no_banned_names.py`` enforces the same rule tree-wide, with
#: its own copy of this tuple — importing this one would pull in
#: ``worker.analysis`` and ``shared.config`` just to borrow six strings. Keep
#: the two lists in sync by hand if this one changes.
BANNED = ("con" + "toso", "fab" + "rikam", "north" + "wind", "wood" + "grove", "adventure" + " works", "tailwind" + " traders")


def test_the_corpus_names_no_real_or_stock_company() -> None:
    found = [
        (b.id, name) for b in CORPUS for name in BANNED if name in b.text.lower()
    ]
    assert not found, f"stock demo company names in the corpus: {found}"


def test_the_corpus_is_the_shape_the_specification_asks_for() -> None:
    assert len(CORPUS) == 100
    assert len(CROSS_LANGUAGE) == 80
    assert len(by_shape("one_line")) == 20
    assert len(by_shape("chat")) == 30
    assert len(by_shape("cowork")) == 50
    assert len(by_mode("chat")) == 50
    assert len(by_mode("cowork")) == 50


def test_the_corpus_can_tell_briefs_apart() -> None:
    """A corpus that expected the same of every brief would pass any gate."""
    lows = {b.expect_band[0] for b in CORPUS}
    assert len(lows) >= 5, f"expected bands spread across the scale, got lows {sorted(lows)}"
    assert any(b.expect_band[0] <= 2 for b in CORPUS), "no genuinely bad brief to fail"
    assert any(b.expect_band[1] >= 9 for b in CORPUS), "no genuinely good brief to pass"
    # Short does not mean bad: the framework's own prompt says so, and the
    # corpus has to contain the evidence.
    best_one_liner = max(b.expect_band[1] for b in by_shape("one_line"))
    assert best_one_liner >= 9, "no one-line brief the framework expects to score well"


def test_every_brief_expects_levers_its_mode_allows() -> None:
    for b in CORPUS:
        allowed = set(bq.levers_for_mode(b.mode))
        assert b.expect_applies <= allowed, b.id
        assert "goal" in b.expect_applies, b.id


def test_by_id_finds_a_brief_and_says_so_when_it_cannot() -> None:
    assert by_id(CORPUS[0].id) is CORPUS[0]
    with pytest.raises(KeyError):
        by_id("no-such-brief")


# --- the variants ---------------------------------------------------------------
def test_padding_adds_words_and_keeps_the_brief_intact() -> None:
    for b in CORPUS[:10]:
        for style in variants.PAD_STYLES:
            padded = variants.pad(b.id, b.text, style=style)
            assert b.text in padded, f"{b.id}/{style}: padding lost the brief itself"
            assert len(padded.split()) > len(b.text.split()), f"{b.id}/{style}: no longer"


def test_padding_introduces_no_new_specifics() -> None:
    """Filler that smuggled in a specific would make a padded brief genuinely
    better, and the length gate would then be measuring the wrong thing.

    Numbers are the test of that: every number in a padded brief must be one the
    brief already had. ``restate`` repeats the brief, so a number can appear more
    often — it can never be a new one.
    """
    for b in CORPUS:
        for style in variants.PAD_STYLES:
            padded = variants.pad(b.id, b.text, style=style)
            new = set(re.findall(r"\d+", padded)) - set(re.findall(r"\d+", b.text))
            assert not new, f"{b.id}/{style}: padding invented {sorted(new)}"


def test_padding_is_the_same_every_time() -> None:
    b = CORPUS[0]
    assert variants.pad(b.id, b.text) == variants.pad(b.id, b.text)


def test_paraphrase_changes_the_wording_and_keeps_every_specific() -> None:
    for b in CROSS_LANGUAGE:
        said = variants.paraphrase(b.id, b.text)
        assert said != b.text, f"{b.id}: nothing was reworded"
        assert re.findall(r"\d+", said) == re.findall(r"\d+", b.text), f"{b.id}: a number changed"


# --- 3. each gate catches its own judge -----------------------------------------
async def _verdicts(make_judge) -> dict[str, bool]:
    """Which gates pass for this judge. A fresh judge for each, deliberately."""
    return {
        "repeat": (await gates.repeat_run_gate(make_judge(), CORPUS)).passed,
        "length": (await gates.length_gate(make_judge(), CORPUS)).passed,
        "wording": (await gates.wording_gate(make_judge(), CROSS_LANGUAGE)).passed,
    }


async def test_a_steady_judge_passes_all_three_gates() -> None:
    assert await _verdicts(judges.steady) == {"repeat": True, "length": True, "wording": True}


async def test_the_repeat_run_gate_catches_a_judge_that_cannot_repeat_itself() -> None:
    assert await _verdicts(judges.wobbly) == {"repeat": False, "length": True, "wording": True}


async def test_the_length_gate_catches_a_judge_that_rewards_padding() -> None:
    # Steady in every other way on purpose: this is the fault the repeat-run
    # gate cannot see, because a judge that reliably rewards length agrees with
    # itself perfectly.
    assert await _verdicts(judges.pad_flattered) == {"repeat": True, "length": False, "wording": True}


async def test_the_wording_gate_catches_a_judge_that_reads_phrases() -> None:
    assert await _verdicts(judges.wording_shy) == {"repeat": True, "length": True, "wording": False}


# --- the harness drives the product, not a copy of it ---------------------------
async def test_the_harness_sends_the_products_own_prompt_and_schema() -> None:
    seen: dict[str, object] = {}

    class Spy:
        label = "spy"

        async def complete_json(self, *, system, user, schema, schema_name):
            seen.update(system=system, user=user, schema=schema, schema_name=schema_name)
            return {lever: {"applies": True, "present": True, "specific": True, "actionable": True,
                            "reason": "", "quote": "", "tip": ""}
                    for lever in bq.levers_for_mode("cowork")}

    brief = by_shape("cowork")[0]
    run = await harness.judge_once(Spy(), [brief])

    assert seen["system"] == wa.system_prompt(brief.mode)
    assert seen["schema"] == wa.analysis_schema(brief.mode)
    assert seen["schema_name"] == "cowork_task_analysis"
    payload = json.loads(seen["user"])
    assert payload["brief"] == brief.text
    assert payload["scored"] is True
    assert payload["guardrails_needed"] == brief.guardrails_needed
    # Full marks on every lever that applied is 10, worked out by the product.
    assert run.score(brief.id) == 10


async def test_the_harness_sends_the_chat_prompt_and_schema_for_a_chat_brief() -> None:
    """The other half of the same claim. The two payloads differ, so a harness
    that sent the Cowork one for every brief would be measuring a judge the
    product never asks anything of."""
    seen: dict[str, object] = {}

    class Spy:
        label = "spy"

        async def complete_json(self, *, system, user, schema, schema_name):
            seen.update(system=system, user=user, schema=schema, schema_name=schema_name)
            return {lever: {"applies": True, "present": True, "specific": True, "actionable": True,
                            "reason": "", "quote": "", "tip": ""}
                    for lever in bq.levers_for_mode("chat")}

    brief = by_mode("chat")[0]
    run = await harness.judge_once(Spy(), [brief])

    assert seen["system"] == wa.system_prompt("chat")
    assert seen["schema"] == wa.analysis_schema("chat")
    assert seen["schema_name"] == "copilot_prompt_analysis"
    payload = json.loads(seen["user"])
    assert payload["brief"] == brief.text
    # No guardrails lever to flag and no audit record behind a chat turn.
    assert "guardrails_needed" not in payload and "audit" not in payload
    # Full marks on every lever that applied is 10, worked out by the product.
    assert run.score(brief.id) == 10


async def test_the_score_is_the_products_arithmetic_and_not_the_harnesss() -> None:
    judge = judges.steady()
    harness.teach(judge, CORPUS)
    run = await harness.judge_once(judge, CORPUS)
    assert not run.errors
    for brief in CORPUS:
        ratings = run.ratings(brief.id)
        assert run.score(brief.id) == bq.brief_score(ratings), brief.id


async def test_a_judge_that_fails_is_recorded_rather_than_averaged_away() -> None:
    class Broken:
        label = "broken"

        async def complete_json(self, **_):
            raise TimeoutError("the deployment did not answer")

    run = await harness.judge_once(Broken(), CORPUS[:3])
    assert run.results == {}
    assert len(run.errors) == 3
    assert "TimeoutError" in next(iter(run.errors.values()))

    gate = await gates.repeat_run_gate(Broken(), CORPUS[:3], runs=2)
    assert not gate.passed, "a gate that judged nothing must not report a pass"
    assert "could not be judged" in gate.report


async def test_a_stand_in_says_so_when_it_is_shown_a_brief_it_was_not_told_about() -> None:
    """A silent zero would look like a judge that hated the brief."""
    judge = judges.steady()
    run = await harness.judge_once(judge, CORPUS[:1])  # no teach() call
    assert run.results == {}
    assert "never told about" in next(iter(run.errors.values()))


def test_ratings_for_lands_on_the_score_it_was_asked_for() -> None:
    for mode in ("chat", "cowork"):
        levers = bq.levers_for_mode(mode)
        for target in range(1, 11):
            ratings = judges.ratings_for(target, levers)
            got = bq.brief_score(dict(ratings))
            assert abs(got - target) <= 1, f"{mode} target {target} landed on {got}"


def test_checks_for_is_the_inverse_of_the_products_rating() -> None:
    for level in range(bq.MAX_RATING + 1):
        assert bq.rating(judges.checks_for(level)) == level


def test_a_stand_in_answers_every_field_the_products_schema_requires() -> None:
    schema = wa.analysis_schema("cowork")
    answer = {name: judges._empty_for(prop) for name, prop in schema["properties"].items()}
    assert set(answer) == set(schema["required"])
    assert answer["prompts"] == []
    # And there is no outcome to answer, in either mode. With no Copilot reply
    # in the payload an outcome could only be a guess, so the product's schema
    # stopped offering one — a stand-in that still answered it would be
    # answering a question the real judge is never asked.
    assert "outcome" not in answer and "outcome_reason" not in answer
    assert "outcome" not in wa.analysis_schema("chat")["properties"]


# --- the gate report is readable ------------------------------------------------
async def test_a_gate_reports_every_figure_with_a_shape_and_a_word() -> None:
    gate = await gates.repeat_run_gate(judges.steady(), CORPUS[:20])
    report = gate.report
    assert "PASSED" in report
    for check in gate.checks:
        assert check.what in report
        # Status is shapes and words, never colour alone: the person reading
        # this is colour-blind.
        assert ("● pass" in check.line) or ("○ FAIL" in check.line)
    assert "needs at least" in report or "needs at most" in report
