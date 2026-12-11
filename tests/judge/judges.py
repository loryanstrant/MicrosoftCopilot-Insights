"""The judges the gates are run against.

Three of these are stand-ins and one is real.

The stand-ins exist to test **the gates**, not the model. A gate that cannot
catch a judge built to fail it is not a gate, so each stand-in is deliberately
broken in one way and ``test_harness.py`` asserts that the matching gate catches
it. They answer from the corpus's own expectations, which makes them circular as
a measure of quality and exactly right as a measure of the measuring — and it
means the whole offline suite runs in seconds with no deployment, no key and no
cost.

:class:`AzureJudge` is the real thing, and it is the only one whose figures mean
anything about brief quality. It is opt-in: ``tests/judge/run.py --judge=azure``
with the endpoint, key and deployment in the environment. CI never runs it,
because CI has no key and a gate that needs one would be a gate that is always
skipped.

Every one of them is a :class:`worker.analysis.Provider`, so the harness drives
the real code path either way.
"""
from __future__ import annotations

import json
import os
import random
from typing import Any

from worker import analysis as wa
from worker import brief_quality as bq

from tests.judge.corpus import Brief

#: How a rating becomes the three cumulative checks the model is actually asked
#: for. The inverse of :func:`worker.brief_quality.rating`, which is what keeps
#: the stand-ins honest: they answer the question the real judge is asked, and
#: let the product work the number out.
def checks_for(rating: int) -> dict[str, bool]:
    return {check: rating > i for i, check in enumerate(bq.CHECKS)}


def ratings_for(target: int, levers: tuple[str, ...]) -> dict[str, int]:
    """Per-lever ratings whose :func:`~worker.brief_quality.brief_score` is closest
    to ``target``.

    Raises the levers round-robin from nothing, keeping the assignment that came
    nearest, so a brief expected to land at 7 is answered as a brief that earns
    7 rather than one that was told to say 7. There is no closed form — the score
    is a weighted ratio over however many levers applied — and a search is both
    short and exact here.
    """
    if not levers:
        return {}
    ratings = {lever: 0 for lever in levers}
    best, best_gap = dict(ratings), abs((bq.brief_score(dict(ratings)) or 1) - target)
    for lever in [lever for _ in range(bq.MAX_RATING) for lever in levers]:
        ratings[lever] += 1
        score = bq.brief_score(dict(ratings)) or 1
        gap = abs(score - target)
        if gap <= best_gap:
            best, best_gap = dict(ratings), gap
        if score >= target:
            break
    return best


def _empty_for(schema: dict[str, Any]) -> Any:
    """A type-correct nothing for one schema property.

    Walks the schema rather than naming the fields, so a stand-in's answer stays
    valid when the product's schema gains one. The lever fields are filled in
    properly by the judge and overwrite whatever this produced.
    """
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "object":
        return {name: _empty_for(prop) for name, prop in (schema.get("properties") or {}).items()}
    return {"array": [], "string": "", "boolean": False, "integer": 0, "number": 0.0}.get(kind)


class StandIn:
    """A deterministic judge that answers from a side table the harness fills in.

    The side table is the point. ``complete_json`` is handed a payload and a
    schema and nothing else — the same arguments the real provider gets — so the
    stand-in needs some way to know which brief it is looking at. The harness
    calls :meth:`learn` for every variant it is about to send, including padded
    and paraphrased ones, and an unregistered brief raises rather than scoring
    zero: a silent zero would look like a judge that hated the brief instead of a
    harness that forgot to mention it.
    """

    def __init__(
        self,
        label: str,
        *,
        seed: str = "judge",
        wobble: float = 0.0,
        applicability_wobble: float = 0.0,
        words_per_bonus: int | None = None,
        wording_shy: bool = False,
    ) -> None:
        self.label = label
        self.seed = seed
        #: Chance per applied lever, per run, of the rating moving by one.
        self.wobble = wobble
        #: Chance per optional lever, per run, of changing its mind about
        #: whether the lever applied at all.
        self.applicability_wobble = applicability_wobble
        #: Levels added for every N words. ``None`` is a judge that does not care
        #: how long a brief is, which is what the framework claims to be.
        self.words_per_bonus = words_per_bonus
        #: Marks a brief down whenever it is not worded exactly as the corpus
        #: wrote it — a judge that recognises phrases rather than reading what a
        #: brief specifies.
        self.wording_shy = wording_shy
        self._known: dict[str, Brief] = {}
        self._seen: dict[str, int] = {}
        #: How many times it was asked anything, for the run report.
        self.calls = 0

    # --- the side table ---------------------------------------------------------
    def learn(self, text: str, brief: Brief) -> None:
        self._known[_key(text)] = brief

    def learn_all(self, texts: dict[str, str], briefs) -> None:
        by_id = {b.id: b for b in briefs}
        for brief_id, text in texts.items():
            self.learn(text, by_id[brief_id])

    # --- the Provider ----------------------------------------------------------
    async def complete_json(
        self, *, system: str, user: str, schema: dict[str, Any], schema_name: str
    ) -> dict[str, Any]:
        self.calls += 1
        payload = json.loads(user)
        text = payload.get("brief") or ""
        brief = self._known.get(_key(text))
        if brief is None:
            raise KeyError(
                "this judge was asked about a brief it was never told about: "
                f"{text[:80]!r}. The harness must call learn() for every variant."
            )
        mode = brief.mode
        answer = {name: _empty_for(prop) for name, prop in (schema.get("properties") or {}).items()}
        answer.update(self._levers(brief, text, mode=mode))
        return answer

    # --- how it makes its mind up ----------------------------------------------
    def _levers(self, brief: Brief, text: str, *, mode: str) -> dict[str, Any]:
        attempt = self._seen.get(_key(text), 0)
        self._seen[_key(text)] = attempt + 1
        rng = random.Random(f"{self.seed}:{brief.id}:{attempt}")

        allowed = bq.levers_for_mode(mode)
        applies = {lever: lever in brief.expect_applies for lever in allowed}
        for lever in allowed:
            # goal is forced on by the product and guardrails is read from the
            # audit log, so changing its mind about either would be discarded
            # before it reached a figure. Wobbling them would understate the
            # damage a wobbly judge does.
            if lever in ("goal", "guardrails"):
                continue
            if rng.random() < self.applicability_wobble:
                applies[lever] = not applies[lever]

        target = round(sum(brief.expect_band) / 2)
        if self.words_per_bonus:
            target += len(text.split()) // self.words_per_bonus
        if self.wording_shy and _key(text) != _key(brief.text):
            target -= 2
        target = max(1, min(10, target))
        on = tuple(lever for lever in allowed if applies[lever])
        ratings = ratings_for(target, on)
        for lever in on:
            if rng.random() < self.wobble:
                ratings[lever] = max(0, min(bq.MAX_RATING, ratings[lever] + rng.choice((-1, 1))))

        out: dict[str, Any] = {}
        for lever in allowed:
            if applies[lever]:
                out[lever] = {
                    "applies": True,
                    "reason": f"a {brief.shape} brief needs {lever}",
                    "quote": text[:120],
                    **checks_for(ratings[lever]),
                    "tip": "" if ratings[lever] == bq.MAX_RATING else f"say more about the {lever}",
                }
            else:
                out[lever] = {
                    "applies": False,
                    "reason": f"this task did not need {lever}",
                    "quote": "",
                    **checks_for(0),
                    "tip": "",
                }
        return out


def _key(text: str) -> str:
    return " ".join((text or "").split()).lower()


# --- the three stand-ins, each broken in one way --------------------------------
def steady(seed: str = "steady") -> StandIn:
    """A judge that is as consistent as the specification asks for.

    A little noise rather than none: a judge with no noise at all would pass
    every gate by construction and prove only that the arithmetic can reach
    100%. This one wobbles enough to be realistic and not enough to fail.
    """
    return StandIn("steady", seed=seed, wobble=0.02, applicability_wobble=0.004)


def wobbly(seed: str = "wobbly") -> StandIn:
    """A judge that cannot repeat itself. The repeat-run gate must catch it."""
    return StandIn("wobbly", seed=seed, wobble=0.55, applicability_wobble=0.3)


def pad_flattered(seed: str = "flattered") -> StandIn:
    """A judge that rewards length. The length gate must catch it.

    Steady in every other respect, which is the point: this is the failure the
    repeat-run gate cannot see, because a judge that reliably rewards padding
    agrees with itself perfectly.
    """
    return StandIn("pad_flattered", seed=seed, words_per_bonus=25)


def wording_shy(seed: str = "shy") -> StandIn:
    """A judge that marks the same brief down for being said differently.

    The failure the cross-language gate is for: it is reading the phrasing
    rather than what the brief specifies, so the same request in other words
    loses two points. Steady and length-blind, so neither of the other two gates
    can see it.
    """
    return StandIn("wording_shy", seed=seed, wording_shy=True)


STAND_INS = {
    "steady": steady,
    "wobbly": wobbly,
    "pad_flattered": pad_flattered,
    "wording_shy": wording_shy,
}


# --- the real one ---------------------------------------------------------------
def azure_judge() -> Any:
    """The real Azure OpenAI provider, from the environment.

    Opt-in and never run in CI. Reads ``JUDGE_AOAI_ENDPOINT``,
    ``JUDGE_AOAI_KEY`` and ``JUDGE_AOAI_DEPLOYMENT`` — its own variables rather
    than the app's, so pointing a validation run at a throwaway deployment can
    never be confused with the deployment the product is using. The endpoint is
    checked by :mod:`shared.llm`, which refuses anything that is not HTTPS on
    443.
    """
    from shared.llm import DEFAULT_MODEL, AzureOpenAIProvider

    endpoint = os.environ.get("JUDGE_AOAI_ENDPOINT", "")
    key = os.environ.get("JUDGE_AOAI_KEY", "")
    if not (endpoint and key):
        raise RuntimeError(
            "The real judge needs JUDGE_AOAI_ENDPOINT and JUDGE_AOAI_KEY in the "
            "environment. Use a stand-in judge for an offline run."
        )
    return AzureOpenAIProvider(
        endpoint=endpoint,
        api_key=key,
        deployment=os.environ.get("JUDGE_AOAI_DEPLOYMENT") or DEFAULT_MODEL,
    )


#: Kept so a reader can see that the harness drives the same seam the product
#: does: both of these satisfy it.
PROVIDER: type = wa.Provider
