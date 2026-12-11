"""A stand-in for Azure OpenAI: valid answers, configurable latency, and 429s.

**Why this is not an HTTP endpoint like the simulated Graph.** ``shared/llm.py``
refuses any Azure OpenAI address that is not ``https`` on port 443, and that
refusal is a real security control: the endpoint setting is administrator-entered
and every outbound call carries the tenant's API key and the full text of
somebody's task brief, so a plain-HTTP or odd-port endpoint would be a way to
send both somewhere else. Adding a switch to turn it off — even one production
refuses to honour — would weaken a control that guards a live key, for the sake
of a test.

So the simulated model is injected at the seam the product already has for it:
``run_analysis(session_factory, provider=...)`` takes a ``Provider``, and
``shared/llm.py`` says in its own docstring that the Protocol exists so tests can
pass a fake. Everything the scale test actually measures about analysis — that a
backlog of 25,000 users' conversations is capped per run, reported, and drained
across runs, and that quota exhaustion fails the conversations rather than the
collection — lives in ``worker/analysis.py``, on this side of that seam. What
sits beyond it is the openai SDK's own HTTP, which is not ours to prove.

Recorded in ``DECISIONS.md`` with the rest of the scale-test design.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
from typing import Any

from faults import CALM, CallStats, FaultProfile

from shared.governance import CONFIDENCE_MAX, CONFIDENCE_MIN, PROMPT_CATEGORIES, SENTIMENTS
from shared.llm import LLMError, RateLimited
from worker.analysis import (
    COMPLEXITY,
    CONFIDENCE_FIELDS,
    DESTINATIONS,
    FUNCTIONS,
    LEVERS,
    SOURCES,
    TASK_TYPES,
)
from worker.brief_quality import CHECKS, MAX_RATING


class QuotaExhausted(RateLimited):
    """What the real thing says when the deployment has no tokens left.

    A subclass of ``shared.llm.RateLimited``, because the point is not to
    invent a new failure: exhausted quota is back-pressure, not a conversation
    that failed. ``run_analysis`` recognises any ``RateLimited`` and holds the
    work in the backlog rather than writing a failed row — that is the
    behaviour being measured.
    """


class SimulatedModel:
    """A ``worker.analysis.Provider`` that answers without a network call.

    Answers are derived from the brief, so the same conversation always gets the
    same analysis and two runs of a profile produce identical rows.
    """

    def __init__(
        self,
        profile: FaultProfile = CALM,
        *,
        stats: CallStats | None = None,
        sleep: Any = asyncio.sleep,
    ) -> None:
        self.profile = profile
        self.stats = stats or CallStats()
        self._sleep = sleep

    async def complete_json(
        self,
        *,
        system: str,
        user: str,
        schema: dict[str, Any],
        schema_name: str,
    ) -> dict[str, Any]:
        count = self.stats.record("aoai:complete_json")
        self.stats.aoai_calls += 1

        if self.profile.aoai_quota_exhausted:
            self.stats.aoai_refusals += 1
            raise QuotaExhausted(
                "Azure OpenAI 429: this deployment has exhausted its quota for "
                "the current period. Retry-After: 3600",
                retry_after=3600.0,
            )
        refuse_one_in = self.profile.aoai_refuse_one_in
        if refuse_one_in and count % refuse_one_in == 0:
            self.stats.aoai_refusals += 1
            raise LLMError("Azure OpenAI 429: too many requests. Retry-After: 10")

        if self.profile.aoai_latency_seconds:
            await self._sleep(self.profile.aoai_latency_seconds)

        answer = _answer(user, schema, schema_name)
        _assert_matches(answer, schema, schema_name)
        return answer


def _lever_answer(rng: random.Random, lever: str) -> dict[str, Any]:
    """One lever, answered the way the judge prompt asks for it.

    The model is never asked for a number: it says whether the lever applied
    and answers three cumulative yes/no checks, and ``worker.brief_quality``
    turns that into the 0-3 rating and the score. So the fake answers checks
    too — a fake that returned a score would be testing arithmetic nobody
    does any more.
    """
    applies = lever == "goal" or rng.random() < 0.85
    passed = rng.randrange(0, MAX_RATING + 1) if applies else 0
    return {
        "applies": applies,
        "reason": (
            "The task could not be done well without it."
            if applies
            else "Nothing about this task turned on it."
        ),
        "quote": "the words in the brief that cover this" if passed else "",
        # Cumulative: the checks pass in order and stop.
        **{check: i < passed for i, check in enumerate(CHECKS)},
        "tip": "Say which one you mean." if applies and passed < MAX_RATING else "",
    }


def _answer(user: str, schema: dict[str, Any], schema_name: str) -> dict[str, Any]:
    """A complete, schema-valid analysis, decided by the brief it answers.

    Every field the schema requires is present and every enum value is a real
    member, because an answer that failed validation would measure the fake
    rather than the product. The *contents* are arbitrary — nothing in the scale
    test asserts that a brief got the right score, only that a complete answer
    is stored, counted and reported.

    The levers come from the schema rather than from :data:`LEVERS`, because the
    schema is built per mode: a chat prompt is offered four levers and answering
    the other three would be an answer the product rejects. There is no outcome
    field in either mode — the product stopped asking for one when it stopped
    storing Copilot's replies, because an outcome with no reply behind it could
    only be a guess — so this answers none, and :func:`_assert_matches` would
    reject it for volunteering one.
    """
    rng = random.Random(hashlib.sha256(user.encode()).hexdigest())
    payload = json.loads(user)
    if schema_name == "prompt_governance":
        # split mode's second call: the payload is {"prompts": [{"index",
        # "text"}]}, a governance-only answer with none of the task's own
        # fields — handled on its own rather than falling through to the
        # "brief"/"scored"/"follow_ups" reads below, none of which exist here.
        return {
            "prompts": [
                {
                    "index": p["index"],
                    **{field: rng.randrange(CONFIDENCE_MIN, CONFIDENCE_MAX + 1) for field in CONFIDENCE_FIELDS},
                }
                for p in payload["prompts"]
            ]
        }
    offered = schema.get("properties") or {}
    # _assert_object() (below) does not recurse into arrays of objects, so it
    # never checks one "prompts" entry's own required/extra fields — but
    # to_row()/prompt_rows() do, so this is still built to match what the real
    # schema asks for: judgement fields always, confidences only when the
    # schema's prompt items offer them (merged mode, or split's governance
    # call above — never split's main call).
    prompt_items = (offered.get("prompts") or {}).get("items", {}).get("properties", {})
    governed = "name_confidence" in prompt_items
    prompts: list[dict[str, Any]] = []
    if payload.get("scored"):
        # index 0 is the brief; every follow_up carries its own index, and the
        # judge is told to invent no others.
        for index in [0] + [f["index"] for f in payload.get("follow_ups") or []]:
            entry = {"index": index, "sentiment": rng.choice(SENTIMENTS), "category": rng.choice(PROMPT_CATEGORIES)}
            if governed:
                entry.update({field: rng.randrange(CONFIDENCE_MIN, CONFIDENCE_MAX + 1) for field in CONFIDENCE_FIELDS})
            prompts.append(entry)
    return {
        **{lever: _lever_answer(rng, lever) for lever in LEVERS if lever in offered},
        "task_type": rng.choice(TASK_TYPES),
        "business_function": rng.choice(FUNCTIONS),
        "use_case": rng.choice(
            [
                "Weekly maintenance review",
                "Safety bulletin drafting",
                "Supplier quote comparison",
                "Overtime reporting",
                "Inspection follow-up",
            ]
        ),
        "data_sources": rng.sample(
            [s for s in SOURCES if s != "none"], rng.randrange(1, 4)
        ),
        "destinations": rng.sample(
            [d for d in DESTINATIONS if d != "none"], rng.randrange(1, 3)
        ),
        "complexity": rng.choice(COMPLEXITY),
        "summary": "A request to gather and summarise operational information.",
        "sentiment": rng.choice(SENTIMENTS),
        "insight": "Shows a routine, well-handled delegation to Cowork.",
        "coaching_tip": "Name where to look, and say what the result is for.",
        "better_prompt": (
            "Summarise the open maintenance requests for the fabrication shop, "
            "say which are waiting on a part, and list them oldest first."
        ),
        "prompts": prompts,
    }


def _assert_matches(
    answer: dict[str, Any], schema: dict[str, Any], schema_name: str
) -> None:
    """Fail loudly if the fake has drifted from the real schema.

    Without this the fake would silently keep answering an old shape after
    somebody adds a field to ``analysis_schema()``, and the scale run would
    report a clean pass for a model answer the product would reject.
    """
    assert schema_name in (
        "cowork_task_analysis",
        "copilot_prompt_analysis",
        "prompt_governance",
    ), schema_name
    _assert_object(answer, schema, "")


def _assert_object(answer: dict[str, Any], schema: dict[str, Any], at: str) -> None:
    """Required fields, no unknown fields, every enum real — at every level.

    The levers are objects of their own, so this recurses: a check renamed
    inside one lever has to fail here too, not only a field added beside them.
    """
    where = f" in {at}" if at else ""
    required = set(schema.get("required") or [])
    missing = required - set(answer)
    assert not missing, (
        f"the simulated model is missing {sorted(missing)}{where} — "
        "worker.analysis.analysis_schema() has gained fields"
    )
    extra = set(answer) - set(schema.get("properties") or {})
    assert not extra, (
        f"the simulated model answers with unknown fields {sorted(extra)}{where}"
    )
    for key, spec in (schema.get("properties") or {}).items():
        name = f"{at}.{key}" if at else key
        if spec.get("type") == "object":
            _assert_object(answer[key], spec, name)
            continue
        allowed = spec.get("enum")
        if allowed:
            assert answer[key] in allowed, f"{name}={answer[key]!r} is not in the schema"
        items = (spec.get("items") or {}).get("enum") if spec.get("items") else None
        if items:
            for value in answer[key]:
                assert value in items, f"{name} contains {value!r}, not in the schema"
