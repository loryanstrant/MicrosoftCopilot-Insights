"""Every prompt whose output other people read carries the no-identifiers rule.

Organisation and executive pages show AI-written summaries, use cases and
opportunities, so a prompt that loses the rule would start putting client,
project or people's names in front of readers who never saw the brief.
"""
from api import metrics
from worker import analysis, catalogue, opportunities
from worker.analysis import NO_IDENTIFIERS


def test_rule_covers_the_details_a_security_review_raised() -> None:
    for word in ("people", "clients", "projects", "properties", "email addresses"):
        assert word in NO_IDENTIFIERS


def test_task_analysis_prompt_applies_it() -> None:
    # Both judges: the rule has to hold for a Copilot Chat conversation as much
    # as for a Cowork task, and the two prompts are built separately.
    for mode in analysis.MODES:
        prompt = analysis.system_prompt(mode)
        assert NO_IDENTIFIERS in prompt, mode
        # The rewritten brief is the person's own and keeps their specifics.
        assert "not to better_prompt" in prompt, mode


def test_catalogue_prompts_apply_it() -> None:
    assert NO_IDENTIFIERS in catalogue.FULL_PROMPT
    assert NO_IDENTIFIERS in catalogue.PLACE_PROMPT


def test_opportunity_prompt_applies_it() -> None:
    assert NO_IDENTIFIERS in opportunities.SYSTEM_PROMPT


def test_suggested_prompt_applies_it() -> None:
    assert NO_IDENTIFIERS in metrics._PROMPT_SYSTEM


def test_prompt_versions_changed_so_existing_text_is_rewritten() -> None:
    # bq-2 added sentiment, the adoption insight, the per-prompt judgements and
    # Cowork's clarifying questions to what the judge is asked for. Bumping it
    # is what makes the next run re-judge every task instead of calling the
    # old answer good enough.
    # Each judge carries its own version, so widening to Copilot Chat did not
    # bump Cowork's and re-bill the tenant for answers it already has.
    # Both bumped again for prompts-only: the judge is no longer shown what
    # Copilot replied, so every stored judgement rests on evidence the judge
    # cannot see any more. The bump is what marks those answers stale — and
    # :data:`analysis.LEGACY_BASIS` is what stops the tenant being billed to
    # redo them all at once without somebody asking for it.
    assert analysis.PROMPT_VERSIONS == {"cowork": "bq-3-prompts-only", "chat": "bq-chat-2-prompts-only"}
    # opp-5 told the recommendation which Copilot apps a use case happens in and
    # forbade proposing that work be handed over when nobody hands it over. Every
    # opportunity is re-assessed once as a result — which is tens of calls, not
    # one per conversation, because a candidate needs several people behind it.
    # opp-6 took task outcomes and the empty-run rate out of the evidence the
    # recommendation is written from: both were read from Copilot's reply, and
    # no reply is stored (``docs/specs/prompts-only-retention.md``). Every
    # opportunity is re-assessed once more as a result, for the same reason the
    # judge versions above were bumped — a stored recommendation cites evidence
    # that is no longer there.
    assert opportunities.PROMPT_VERSION == "opp-6"


def test_frustration_classifier_applies_shared_rule():
    from worker.frustration import SYSTEM_PROMPT
    assert NO_IDENTIFIERS in SYSTEM_PROMPT
