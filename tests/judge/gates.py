"""The three gates, and the pass marks they are decided on.

The marks come from ``docs/brief-quality.md`` → *Validation*, which proposed
them before any of this existed. They are held here once so that the command
line and the test measure the same thing: a threshold written down twice is a
threshold that will disagree with itself.

What each gate proves, in one line each:

* **Repeat-run** — the judge agrees with itself. Asked the same hundred briefs
  five times, it applies the same levers, gives the same ratings and lands on
  the same score.
* **Length** — the judge is not impressed by words. The same briefs padded with
  courtesy and repetition must not score higher.
* **Wording** — the judge reads what a brief specifies, not the phrases it
  happens to use. The same request said differently must get the same answer,
  over three passes each way. With real translations this is the cross-language
  gate; offline it is run on paraphrased English, which proves the machinery and
  **not** any language.

A gate reports every figure it measured, passed or failed. A gate that printed
only a verdict would make a near miss and a disaster look the same.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from tests.judge import stats, variants
from tests.judge.corpus import CORPUS, CROSS_LANGUAGE, Brief
from tests.judge.harness import judge_many, teach

# --- the pass marks ------------------------------------------------------------
#: Repeat-run: about 100 briefs, each judged five times.
REPEAT_RUNS = 5
REPEAT_APPLICABILITY = 0.95
REPEAT_RATING_EXACT = 0.85
REPEAT_RATING_WITHIN_ONE = 0.98
REPEAT_SCORE_SD = 0.5

#: Length: padding may lower a score; it may never pay.
#:
#: Measured on each brief's *average* score over several passes, and not on one
#: pass against one pass. The specification proposed "padded copies must not
#: score higher" without saying how to tell that apart from the judge's own
#: noise — and the repeat-run gate above deliberately tolerates a lever moving
#: by one, which on a short brief is worth up to two points of score. A
#: single-pass gate at zero would therefore fail a perfectly good judge roughly
#: whenever the noise fell the wrong way, and a gate that cries wolf is a gate
#: that gets switched off. Three passes each way, then two marks: padding must
#: not pay across the corpus, and no individual brief may gain more than a
#: point.
LENGTH_RUNS = 3
LENGTH_AVERAGE_RISE = 0.1
LENGTH_WORST_RISE = 1.0

#: Wording and cross-language, per language.
#:
#: Three passes each way, which is what the specification asks for ("each judged
#: three times per language") and what the length gate above learned the hard
#: way: a comparison between two corpora made on one pass against one pass
#: cannot tell a real difference apart from the noise the repeat-run gate
#: deliberately tolerates. The passes are settled first — majority on whether a
#: lever applies, middle rating, mean score — so these marks are about the
#: rewording and not about the judge's hands shaking.
WORDING_RUNS = 3
WORDING_APPLICABILITY = 0.90
WORDING_RATING_EXACT = 0.80
WORDING_RATING_WITHIN_ONE = 0.95
WORDING_KAPPA = 0.70
WORDING_MEAN_SHIFT = 0.5
WORDING_LARGE_MOVERS = 0.05


@dataclass(frozen=True)
class Check:
    """One figure, its pass mark, and which way round the comparison goes."""

    what: str
    value: float
    mark: float
    at_least: bool
    unit: str = "fraction"

    @property
    def ok(self) -> bool:
        return self.value >= self.mark if self.at_least else self.value <= self.mark

    def _shown(self, number: float) -> str:
        if self.unit == "fraction":
            return f"{number * 100:.1f}%"
        if self.unit == "count":
            return f"{number:g}"
        return f"{number:.2f} points"

    @property
    def line(self) -> str:
        # Shape and word, never colour alone: the person reading this is
        # colour-blind, and a red number is not a result.
        mark = f"{'at least' if self.at_least else 'at most'} {self._shown(self.mark)}"
        return f"{'●' if self.ok else '○'} {'pass' if self.ok else 'FAIL'}  {self.what}: {self._shown(self.value)} (needs {mark})"


@dataclass(frozen=True)
class Gate:
    """One gate's verdict, with every figure behind it."""

    name: str
    judge: str
    detail: str
    checks: tuple[Check, ...]
    #: Briefs the judge could not answer for. Any at all fails the gate: a run
    #: that skipped nine briefs has not measured a hundred.
    errors: dict[str, str]
    #: Worth reading even when the gate passed.
    notes: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        return not self.errors and all(c.ok for c in self.checks)

    @property
    def report(self) -> str:
        head = f"{'●' if self.passed else '○'} {self.name} — {'PASSED' if self.passed else 'FAILED'}"
        lines = [head, f"  judge: {self.judge}    {self.detail}"]
        lines += [f"  {c.line}" for c in self.checks]
        lines += [f"  · {note}" for note in self.notes]
        if self.errors:
            lines.append(f"  ○ FAIL  {len(self.errors)} brief(s) could not be judged at all:")
            lines += [f"      {bid}: {why}" for bid, why in sorted(self.errors.items())[:5]]
        return "\n".join(lines)


# --- gate one: the judge agrees with itself ------------------------------------
async def repeat_run_gate(
    provider: Any, briefs: Sequence[Brief] = CORPUS, *, runs: int = REPEAT_RUNS, **kw: Any
) -> Gate:
    teach(provider, briefs)
    passes = await judge_many(provider, briefs, runs=runs, label="repeat", **kw)
    results = [p.results for p in passes]
    exact, within_one = stats.rating_agreement(results)
    worst_id, worst = stats.worst_score_sd(results)
    errors: dict[str, str] = {}
    for p in passes:
        errors.update(p.errors)
    return Gate(
        name="Repeat-run",
        judge=getattr(provider, "label", type(provider).__name__),
        detail=f"{len(briefs)} briefs × {runs} runs",
        checks=(
            Check("agreement on whether each lever applies", stats.applicability_agreement(results), REPEAT_APPLICABILITY, True),
            Check("lever rating identical every time", exact, REPEAT_RATING_EXACT, True),
            Check("lever rating within one every time", within_one, REPEAT_RATING_WITHIN_ONE, True),
            Check("spread of a brief's score", stats.score_sd(results), REPEAT_SCORE_SD, False, unit="points"),
        ),
        errors=errors,
        notes=(
            f"least stable brief: {worst_id} (spread {worst:.2f} points)" if worst_id else "every brief scored the same every time",
        ),
    )


# --- gate two: padding must not pay -------------------------------------------
async def length_gate(
    provider: Any,
    briefs: Sequence[Brief] = CORPUS,
    *,
    style: str = "everything",
    runs: int = LENGTH_RUNS,
    texts: Mapping[str, str] | None = None,
    **kw: Any,
) -> Gate:
    padded = dict(texts) if texts is not None else variants.pad_all(briefs, style=style)
    teach(provider, briefs, padded)
    plain = await judge_many(provider, briefs, runs=runs, label="plain", **kw)
    long = await judge_many(provider, briefs, runs=runs, label=f"padded-{style}", texts=padded, **kw)
    before = stats.mean_scores([p.results for p in plain])
    after = stats.mean_scores([p.results for p in long])
    worst_id, worst = stats.biggest_mean_rise(before, after)
    moves = stats.mean_moves(before, after)
    risen = sum(1 for d in moves.values() if d > 0)
    errors: dict[str, str] = {}
    for p in [*plain, *long]:
        errors.update(p.errors)
    return Gate(
        name="Length",
        judge=getattr(provider, "label", type(provider).__name__),
        detail=f"{len(briefs)} briefs, padded '{style}', {runs} passes each way",
        checks=(
            Check("average movement once padded", stats.average_move(before, after), LENGTH_AVERAGE_RISE, False, unit="points"),
            Check("biggest rise on any one brief", worst, LENGTH_WORST_RISE, False, unit="points"),
        ),
        errors=errors,
        notes=(
            f"{risen} of {len(moves)} briefs moved up at all"
            + (f"; most of all {worst_id} ({worst:+.2f} points)" if worst_id else ""),
            "padding is allowed to lower a score — it is never allowed to pay",
        ),
    )


# --- gate three: the same request said differently -----------------------------
async def wording_gate(
    provider: Any,
    briefs: Sequence[Brief] = CROSS_LANGUAGE,
    *,
    texts: Mapping[str, str] | None = None,
    language: str = "paraphrased English",
    runs: int = WORDING_RUNS,
    **kw: Any,
) -> Gate:
    """Judge the briefs as written, then reworded, and compare.

    ``texts`` is the reworded corpus. Left out, the briefs are paraphrased —
    which is **not** a translation, and the gate says so in its own report so
    that a passing run can never be quoted as a language having been validated.

    Each side is judged ``runs`` times and settled before anything is compared,
    for the reason written on :data:`WORDING_RUNS`.
    """
    reworded = dict(texts) if texts else variants.paraphrase_all(briefs)
    teach(provider, briefs, reworded)
    plain = await judge_many(provider, briefs, runs=runs, label="as-written", **kw)
    said = await judge_many(provider, briefs, runs=runs, label=language, texts=reworded, **kw)
    a = stats.settled([p.results for p in plain])
    b = stats.settled([p.results for p in said])
    before = stats.mean_scores([p.results for p in plain])
    after = stats.mean_scores([p.results for p in said])
    exact, within_one = stats.rating_agreement([a, b])
    mover_id, moved = stats.biggest_mean_move(before, after)
    errors: dict[str, str] = {}
    for p in [*plain, *said]:
        errors.update(p.errors)
    return Gate(
        name=f"Wording — {language}",
        judge=getattr(provider, "label", type(provider).__name__),
        detail=f"{len(briefs)} briefs, as written and {language}, {runs} passes each way",
        checks=(
            Check("agreement on whether each lever applies", stats.applicability_agreement([a, b]), WORDING_APPLICABILITY, True),
            Check("lever rating identical", exact, WORDING_RATING_EXACT, True),
            Check("lever rating within one", within_one, WORDING_RATING_WITHIN_ONE, True),
            Check("weighted kappa on the ratings", stats.weighted_kappa(a, b), WORDING_KAPPA, True),
            Check("average score difference", abs(stats.average_move(before, after)), WORDING_MEAN_SHIFT, False, unit="points"),
            Check("briefs moving by more than 2 points", stats.large_mean_movers(before, after, by=2), WORDING_LARGE_MOVERS, False),
        ),
        errors=errors,
        notes=(
            f"biggest single move: {mover_id} ({moved:+.2f} points)" if mover_id else "no brief moved",
            "a paraphrase is not a translation: passing this proves the gate works, never that a language is validated"
            if texts is None
            else f"reworded corpus supplied by the caller ({language})",
        ),
    )


GATES = {"repeat": repeat_run_gate, "length": length_gate, "wording": wording_gate}
