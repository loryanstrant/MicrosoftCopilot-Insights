"""The arithmetic the gates are decided on.

``docs/brief-quality.md`` → *Validation* sets the pass marks; this module works
them out. Nothing here knows about Azure OpenAI, about the corpus, or about how
a judgement was produced — it takes judgements and returns figures, so the
thresholds can be argued about separately from the plumbing that reaches them.

A judgement is one brief judged once::

    {"ratings": {"goal": 3, "context": None, ...}, "score": 9}

``None`` is a lever that did not apply, which is a different answer from 0 and
is never averaged with one. A *run* is a whole corpus judged once, keyed by
brief id, and every figure below is computed across several runs of the same
corpus — or across two runs of corpora that correspond brief for brief, which is
how the padded and translated comparisons work.

Two deliberate choices, because both change what a figure means:

* **Agreement is unanimity, not pairwise.** A cell counts as agreed only when
  every run said the same thing. Five runs that split four-to-one score zero for
  that cell rather than 0.6. The gate is about a judge that can be relied on,
  and "mostly agreed with itself" is the thing being guarded against.
* **The spread of a score is the population standard deviation**, not the
  sample one. These are all the runs there are, not a sample drawn from more.
* **A comparison between two *corpora* is made on several passes of each, settled
  first.** One pass against one pass cannot tell a real difference apart from the
  judge's own noise. :func:`settled` and :func:`mean_scores` collapse the passes;
  the padded and reworded comparisons both go through them.
"""
from __future__ import annotations

import statistics
from typing import Any, Mapping, Sequence

#: One brief judged once.
Judgement = Mapping[str, Any]
#: A whole corpus judged once, keyed by brief id.
Run = Mapping[str, Judgement]

#: Ratings run 0-3 (``worker.brief_quality.MAX_RATING``). Held here as well so
#: the kappa weighting does not import the product to find out how wide its own
#: scale is — a change to one should fail a test, not silently rescale the other.
RATING_MAX = 3


def _ratings(run: Run, brief_id: str) -> dict[str, int | None]:
    got = run.get(brief_id) or {}
    ratings = got.get("ratings") or {}
    return dict(ratings)


def _cells(runs: Sequence[Run]) -> list[tuple[str, str]]:
    """Every (brief, lever) pair any run had an opinion about, in a fixed order.

    Sorted rather than set-ordered: these figures are printed and written down,
    and two runs of the same corpus must produce the same report.
    """
    seen: set[tuple[str, str]] = set()
    for run in runs:
        for brief_id in run:
            for lever in _ratings(run, brief_id):
                seen.add((brief_id, lever))
    return sorted(seen)


def applicability_agreement(runs: Sequence[Run]) -> float:
    """How often every run agreed on whether a lever applied at all.

    The first gate in the specification, and the one that matters most: a judge
    that cannot decide whether a brief needed sources is not disagreeing about
    quality, it is disagreeing about the question.
    """
    cells = _cells(runs)
    if not cells or len(runs) < 2:
        return 1.0
    agreed = 0
    for brief_id, lever in cells:
        answers = {(_ratings(run, brief_id).get(lever) is not None) for run in runs}
        if len(answers) == 1:
            agreed += 1
    return agreed / len(cells)


def rating_agreement(runs: Sequence[Run]) -> tuple[float, float]:
    """``(exact, within one)`` over the cells every run said applied.

    Cells where the runs disagreed about applicability are left out on purpose:
    they are already counted against the judge by
    :func:`applicability_agreement`, and counting them twice would make one
    fault look like two.
    """
    cells = _cells(runs)
    if not cells or len(runs) < 2:
        return 1.0, 1.0
    exact = near = total = 0
    for brief_id, lever in cells:
        values = [_ratings(run, brief_id).get(lever) for run in runs]
        if any(v is None for v in values):
            continue
        total += 1
        if len(set(values)) == 1:
            exact += 1
        if max(values) - min(values) <= 1:
            near += 1
    if not total:
        return 1.0, 1.0
    return exact / total, near / total


def score_sd(runs: Sequence[Run]) -> float:
    """The mean spread of a brief's score across repeated judgements.

    Averaged over briefs rather than pooled, so one wildly unstable brief shows
    up as itself instead of being diluted by ninety-nine steady ones.
    """
    if len(runs) < 2:
        return 0.0
    spreads: list[float] = []
    for brief_id in sorted({b for run in runs for b in run}):
        scores = [(run.get(brief_id) or {}).get("score") for run in runs]
        got = [s for s in scores if s is not None]
        if len(got) < 2:
            continue
        spreads.append(statistics.pstdev(got))
    return statistics.fmean(spreads) if spreads else 0.0


def worst_score_sd(runs: Sequence[Run]) -> tuple[str | None, float]:
    """The single least stable brief, and its spread.

    A mean that passes can still hide one brief the judge cannot make its mind
    up about, and that brief is the one worth reading.
    """
    worst_id: str | None = None
    worst = 0.0
    for brief_id in sorted({b for run in runs for b in run}):
        got = [s for s in ((run.get(brief_id) or {}).get("score") for run in runs) if s is not None]
        if len(got) < 2:
            continue
        spread = statistics.pstdev(got)
        if spread > worst:
            worst_id, worst = brief_id, spread
    return worst_id, worst


def mean_scores(runs: Sequence[Run]) -> dict[str, float]:
    """Each brief's average score over several passes.

    What the length comparison is made on. A single pass against a single pass
    cannot tell padding apart from the judge's own noise: the repeat-run gate
    deliberately tolerates a lever moving by one, and on a short brief one lever
    is worth up to two points of score. Averaging first is what makes "padding
    did not pay" a claim about padding.
    """
    out: dict[str, float] = {}
    for brief_id in sorted({b for run in runs for b in run}):
        got = [s for s in ((run.get(brief_id) or {}).get("score") for run in runs) if s is not None]
        if got:
            out[brief_id] = statistics.fmean(got)
    return out


def mean_moves(before: Mapping[str, float], after: Mapping[str, float]) -> dict[str, float]:
    """Signed movement of each brief's average score. Positive means it rose."""
    return {k: after[k] - before[k] for k in sorted(set(before) & set(after))}


def average_move(before: Mapping[str, float], after: Mapping[str, float]) -> float:
    """The corpus-wide average movement, signed."""
    moves = mean_moves(before, after)
    return statistics.fmean(moves.values()) if moves else 0.0


def biggest_mean_rise(
    before: Mapping[str, float], after: Mapping[str, float]
) -> tuple[str | None, float]:
    """The brief whose average score rose most, and by how much."""
    moves = mean_moves(before, after)
    if not moves:
        return None, 0.0
    brief_id = max(moves, key=lambda k: moves[k])
    return (brief_id, moves[brief_id]) if moves[brief_id] > 0 else (None, 0.0)


def biggest_mean_move(
    before: Mapping[str, float], after: Mapping[str, float]
) -> tuple[str | None, float]:
    """The brief whose average score moved furthest either way, and by how much.

    The wording comparison is two-sided, unlike the length one: a judge that
    marks a reworded brief *down* has failed to read what the brief specifies
    just as surely as one that marks it up.
    """
    moves = mean_moves(before, after)
    if not moves:
        return None, 0.0
    brief_id = max(moves, key=lambda k: abs(moves[k]))
    return (brief_id, moves[brief_id]) if moves[brief_id] else (None, 0.0)


def large_mean_movers(
    before: Mapping[str, float], after: Mapping[str, float], *, by: float = 2
) -> float:
    """The share of briefs whose average score moved by more than ``by`` points.

    The averaged counterpart of :func:`large_movers`, and strictly more than for
    the same reason: a brief that moved exactly 2 has not moved by more than 2.
    """
    moves = mean_moves(before, after)
    if not moves:
        return 0.0
    return sum(1 for d in moves.values() if abs(d) > by) / len(moves)


def settled(runs: Sequence[Run]) -> dict[str, dict[str, Any]]:
    """Collapse several passes of one corpus into the answer the judge settled on.

    A lever applies when more than half the passes said it applied; its rating is
    the middle one of the passes that gave it a rating; the score is the mean.
    Returned in the same shape a single pass has, so every figure in this module
    can be computed on it.

    Why settle at all: the wording comparison asks whether *rewording* changed
    the judge's answer, and a single pass each way cannot tell that apart from the
    noise the repeat-run gate explicitly tolerates. Majority of three is the
    ordinary way out of that, and the specification asks for three passes per
    language. With an odd number of passes the settled rating is always one a pass
    actually gave — no invented half-ratings.
    """
    out: dict[str, dict[str, Any]] = {}
    for brief_id in sorted({b for run in runs for b in run}):
        seen = [_ratings(run, brief_id) for run in runs if brief_id in run]
        ratings: dict[str, int | None] = {}
        for lever in sorted({lever for r in seen for lever in r}):
            votes = [r[lever] for r in seen if lever in r]
            applied = [v for v in votes if v is not None]
            ratings[lever] = (
                int(statistics.median_low(applied)) if len(applied) * 2 > len(votes) else None
            )
        scores = [s for s in ((run.get(brief_id) or {}).get("score") for run in runs) if s is not None]
        out[brief_id] = {
            "ratings": ratings,
            "score": statistics.fmean(scores) if scores else None,
        }
    return out


def weighted_kappa(a: Run, b: Run) -> float:
    """Linear-weighted Cohen's kappa over the ratings the two runs share.

    Chance-corrected, because two judges that both say "2" to everything agree
    perfectly and have told you nothing. Linear weights rather than quadratic:
    the specification's pass mark was set against linear, and quadratic would
    quietly forgive the two-point disagreements the gate exists to catch.

    Returns 1.0 when there is nothing to disagree about — one rating used
    throughout by both runs — because the alternative, 0.0, reads as total
    disagreement when what happened was total agreement.
    """
    pairs: list[tuple[int, int]] = []
    for brief_id in sorted(set(a) & set(b)):
        left, right = _ratings(a, brief_id), _ratings(b, brief_id)
        for lever in sorted(set(left) & set(right)):
            x, y = left.get(lever), right.get(lever)
            if x is None or y is None:
                continue
            pairs.append((int(x), int(y)))
    if not pairs:
        return 1.0
    n = len(pairs)
    levels = range(RATING_MAX + 1)
    observed = {(x, y): 0 for x in levels for y in levels}
    for pair in pairs:
        observed[pair] += 1
    left_total = {x: sum(observed[(x, y)] for y in levels) for x in levels}
    right_total = {y: sum(observed[(x, y)] for x in levels) for y in levels}

    def weight(x: int, y: int) -> float:
        return abs(x - y) / RATING_MAX

    disagree = sum(weight(x, y) * observed[(x, y)] for x in levels for y in levels) / n
    expected = sum(
        weight(x, y) * left_total[x] * right_total[y] for x in levels for y in levels
    ) / (n * n)
    if expected == 0:
        return 1.0
    return 1 - disagree / expected


def score_shifts(a: Run, b: Run) -> dict[str, int]:
    """How far each brief's score moved from ``a`` to ``b``, signed.

    Positive means ``b`` scored it higher. Briefs missing a score in either run
    are left out rather than treated as zero movement.
    """
    out: dict[str, int] = {}
    for brief_id in sorted(set(a) & set(b)):
        before = (a.get(brief_id) or {}).get("score")
        after = (b.get(brief_id) or {}).get("score")
        if before is None or after is None:
            continue
        out[brief_id] = int(after) - int(before)
    return out


def mean_score_shift(a: Run, b: Run) -> float:
    """The average signed movement. Zero means the two runs agree on the whole."""
    shifts = score_shifts(a, b)
    return statistics.fmean(shifts.values()) if shifts else 0.0


def largest_rise(a: Run, b: Run) -> tuple[str | None, int]:
    """The brief ``b`` rewarded most over ``a``.

    The length gate is one-sided — padding scoring *lower* is fine, padding
    scoring *higher* is the fault — so the figure it needs is the biggest rise,
    not the biggest change.
    """
    shifts = score_shifts(a, b)
    if not shifts:
        return None, 0
    brief_id = max(shifts, key=lambda k: shifts[k])
    return brief_id, shifts[brief_id]


def large_movers(a: Run, b: Run, *, by: int = 2) -> float:
    """The share of briefs whose score moved by more than ``by`` points.

    Strictly more than, matching the specification's "no more than 5% of briefs
    moving by more than 2 points": a brief that moved exactly 2 has not moved
    by more than 2.
    """
    shifts = score_shifts(a, b)
    if not shifts:
        return 0.0
    return sum(1 for d in shifts.values() if abs(d) > by) / len(shifts)
