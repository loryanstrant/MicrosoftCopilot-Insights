"""The three brief-quality gates (``docs/brief-quality.md`` → Validation).

These run on every change, in seconds, with no key and no deployment, against
the steady stand-in judge. What they protect is not the model's taste — it is
everything around it: the prompt still asks for the levers, the schema still
accepts the answer, :func:`worker.brief_quality.read_levers` still reads it, and
the arithmetic still turns it into a score. Break any of that and a gate goes
red here rather than in somebody's report.

The figures that say anything about *brief quality* come from the real judge,
which is opt-in (:func:`test_the_real_judge_passes_the_gates`) and never run in
CI, because CI has no key. They are written down in ``docs/judge-results.md``.
"""
from __future__ import annotations

import os

import pytest

from tests.judge import gates, judges
from tests.judge.corpus import CORPUS, CROSS_LANGUAGE


async def test_the_judge_agrees_with_itself() -> None:
    gate = await gates.repeat_run_gate(judges.steady(), CORPUS)
    assert gate.passed, "\n" + gate.report


async def test_padding_a_brief_does_not_pay() -> None:
    gate = await gates.length_gate(judges.steady(), CORPUS)
    assert gate.passed, "\n" + gate.report


async def test_the_same_request_said_differently_gets_the_same_answer() -> None:
    gate = await gates.wording_gate(judges.steady(), CROSS_LANGUAGE)
    assert gate.passed, "\n" + gate.report


@pytest.mark.judge
@pytest.mark.skipif(
    not os.environ.get("JUDGE_AOAI_ENDPOINT"),
    reason="the real judge needs JUDGE_AOAI_ENDPOINT and JUDGE_AOAI_KEY",
)
async def test_the_real_judge_passes_the_gates() -> None:
    """The gates against Azure OpenAI. Minutes and money, so it is opt-in.

    One fresh provider per gate, for the same reason ``run.py`` uses one: a
    gate's figures must not depend on what ran before it.
    """
    reports = []
    for gate in (
        await gates.repeat_run_gate(judges.azure_judge(), CORPUS),
        await gates.length_gate(judges.azure_judge(), CORPUS),
        await gates.wording_gate(judges.azure_judge(), CROSS_LANGUAGE),
    ):
        reports.append(gate.report)
    failed = [r for r in reports if "FAILED" in r]
    assert not failed, "\n\n".join(reports)
