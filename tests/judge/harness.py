"""Running the corpus through the product's own judging path.

The whole value of this harness is that it does **not** reimplement anything.
The prompt is :func:`worker.analysis.system_prompt`, the schema is
:func:`worker.analysis.analysis_schema`, the payload has the keys
:func:`worker.analysis.build_inputs` builds, the answer is read by
:func:`worker.brief_quality.read_levers` and the score comes from
:func:`worker.brief_quality.brief_score`. Swap in a different judge and
everything else is the shipping code. A harness with its own copy of the prompt
would validate the copy.

What it leaves out, on purpose: the database, the sampling, the rate-limit
back-pressure and the per-prompt governance rows. None of them can change a
lever rating, and leaving them out is what makes a hundred briefs judged five
times a thing that runs in seconds.
"""
from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from worker import analysis as wa
from worker import brief_quality as bq

from tests.judge.corpus import Brief

#: How many judgements are in flight at once. Four by default: enough that a
#: hundred briefs against a real deployment finishes in minutes, few enough that
#: it does not trip the rate limit the product spends so much effort respecting.
#: ``JUDGE_CONCURRENCY`` overrides it, which is how a run against a small
#: deployment is slowed down without editing anything.
DEFAULT_CONCURRENCY = int(os.environ.get("JUDGE_CONCURRENCY") or 4)


@dataclass(frozen=True)
class JudgeRun:
    """One pass of the corpus through one judge.

    ``results`` is keyed by brief id and shaped for :mod:`tests.judge.stats`:
    ``{"ratings": {lever: 0-3 or None}, "score": 1-10 or None, "detail": ...}``.
    """

    label: str
    results: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Briefs the judge could not answer for, and why. A gate with anything in
    #: here has not measured what it claims to: it is reported, never averaged
    #: away.
    errors: dict[str, str] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.results)

    def score(self, brief_id: str) -> int | None:
        return (self.results.get(brief_id) or {}).get("score")

    def ratings(self, brief_id: str) -> dict[str, int | None]:
        return (self.results.get(brief_id) or {}).get("ratings") or {}


def payload_for(brief: Brief, text: str | None = None) -> dict[str, Any]:
    """The payload, with the keys the product sends **for that brief's mode**.

    One brief, no follow-ups, no final answer and no audit record: a brief judged
    on its own words, which is what the framework says it judges ("never mark a
    brief down because Copilot misunderstood it"). Leaving ``follow_ups`` empty
    is deliberate — a corpus brief has no run behind it, and inventing one would
    make the gate measure a conversation rather than a brief.

    Mode-aware because the two payloads differ: a chat conversation is never
    sent ``guardrails_needed``, an ``audit`` key or the agent's run times, and a
    harness that sent them anyway would stop being able to claim it sends what
    the product sends.
    """
    words = text if text is not None else brief.text
    if brief.mode == "cowork":
        return {
            "scored": True,
            "guardrails_needed": brief.guardrails_needed,
            "how_it_started": "typed by the person",
            "brief": words,
            "follow_ups": [],
            "final_answer": "",
            "working_minutes": None,
            "waiting_minutes": None,
            "audit": None,
        }
    return {
        "scored": True,
        # The corpus does not say which app a chat brief was typed into, and
        # guessing one would be the harness inventing evidence.
        "app": None,
        "how_it_started": "typed by the person",
        "brief": words,
        "follow_ups": [],
        "final_answer": "",
    }


async def judge_once(
    provider: Any,
    briefs: Sequence[Brief],
    *,
    label: str = "run",
    texts: Mapping[str, str] | None = None,
    governance: bool = True,
    concurrency: int | None = None,
) -> JudgeRun:
    """Judge every brief once.

    ``texts`` replaces a brief's wording without changing what is expected of
    it, which is how the padded and paraphrased passes reuse the same corpus.
    ``governance`` mirrors the product's merged mode; turning it off measures a
    prompt the product does not use, so the figures stop being about the
    shipping judge.
    """
    run = JudgeRun(label=label)
    sem = asyncio.Semaphore(concurrency or DEFAULT_CONCURRENCY)

    async def one(brief: Brief) -> None:
        text = (texts or {}).get(brief.id)
        payload = payload_for(brief, text)
        async with sem:
            try:
                result = await provider.complete_json(
                    system=wa.system_prompt(brief.mode, governance=governance),
                    user=json.dumps(payload, ensure_ascii=False, indent=1),
                    schema=wa.analysis_schema(brief.mode, governance=governance),
                    schema_name=wa.SCHEMA_NAMES[brief.mode],
                )
            except Exception as exc:  # noqa: BLE001 - recorded per brief
                run.errors[brief.id] = f"{type(exc).__name__}: {exc}"[:300]
                return
        ratings, detail = bq.read_levers(
            result, mode=brief.mode, guardrails_needed=brief.guardrails_needed
        )
        run.results[brief.id] = {
            "ratings": ratings,
            "score": bq.brief_score(ratings),
            "detail": detail,
        }

    await asyncio.gather(*(one(b) for b in briefs))
    return run


async def judge_many(
    provider: Any,
    briefs: Sequence[Brief],
    *,
    runs: int = 5,
    label: str = "repeat",
    texts: Mapping[str, str] | None = None,
    governance: bool = True,
    concurrency: int | None = None,
) -> list[JudgeRun]:
    """Judge every brief ``runs`` times, one pass after another.

    Sequential passes rather than one big fan-out: the repeat-run gate is about
    a judge asked the same question again, and interleaving the passes would
    hand a real provider the same brief several times at once, which is not the
    question being asked.
    """
    out: list[JudgeRun] = []
    for i in range(runs):
        out.append(
            await judge_once(
                provider,
                briefs,
                label=f"{label}-{i + 1}",
                texts=texts,
                governance=governance,
                concurrency=concurrency,
            )
        )
    return out


def teach(provider: Any, briefs: Iterable[Brief], texts: Mapping[str, str] | None = None) -> None:
    """Tell a stand-in judge which briefs it is about to be shown.

    Does nothing for the real provider, which needs no telling. Here rather than
    in the gates so that no gate has to know which kind of judge it is driving.
    """
    learn = getattr(provider, "learn", None)
    if learn is None:
        return
    for brief in briefs:
        learn(brief.text, brief)
        swapped = (texts or {}).get(brief.id)
        if swapped:
            learn(swapped, brief)
