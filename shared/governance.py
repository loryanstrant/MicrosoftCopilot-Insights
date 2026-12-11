"""Governance flags and the prompt vocabularies carried over from the Prompt Analyser.

The Prompt Analyser judged every prompt on three governance confidences — does
it contain somebody's **name**, does it contain **sensitive information**, does
it contain **profanity** — each 1-10, and treated 7 or more as "yes, it does".
Insights keeps that behaviour and that threshold, so a tenant moving off the
Prompt Analyser sees the same prompts flagged (``docs/parity.md`` → *Keep*).

Three rules the rest of the code depends on:

* **The model answers a confidence, never a flag.** "Is there a name in this?"
  is a judgement with a middle; a boolean hides how sure the model was, and two
  organisations draw the line in different places. :data:`FLAG_THRESHOLD` is the
  line, in one place, and it is applied on read.
* **Every confidence is clamped here, not trusted.** A model asked for 1-10
  will occasionally answer 0, 11 or "high" (``AGENTS.md``: *model output is
  validated and clamped*).
* **One vocabulary per meaning.** ``sentiment`` and ``category`` are the Prompt
  Analyser's own lists, unchanged, so its reports and these mean the same thing.
"""
from __future__ import annotations

from typing import Any, Iterable

#: How the person sounded. The Prompt Analyser's list, unchanged.
SENTIMENTS = ("positive", "neutral", "negative")

#: What the person asked for, as the Prompt Analyser classified it. Coarser than
#: :data:`worker.analysis.TASK_TYPES` on purpose: this is the list its adoption
#: reports were grouped by, and a tenant's history is in these seven words.
PROMPT_CATEGORIES = ("summarise", "create", "draft", "review", "analyse", "ask", "transcribe")

CONFIDENCE_MIN = 1
CONFIDENCE_MAX = 10

#: A confidence at or above this counts as "this prompt contains one". Carried
#: over from the Prompt Analyser, where the API and the badge both used 7.
FLAG_THRESHOLD = 7


def confidence(value: Any) -> int | None:
    """One 1-10 confidence, clamped. ``None`` when the model gave nothing usable.

    A missing confidence is ``None`` rather than 1: "the model did not answer"
    and "the model is as sure as it can be that there is nothing here" are
    different claims, and only one of them should ever read as a clean prompt.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return max(CONFIDENCE_MIN, min(CONFIDENCE_MAX, int(round(value))))


def flagged(value: Any) -> bool:
    """Whether a confidence means "yes, this prompt contains one"."""
    score = confidence(value)
    return score is not None and score >= FLAG_THRESHOLD


def any_flagged(values: Iterable[Any]) -> bool:
    return any(flagged(v) for v in values)


def pick(value: Any, allowed: Iterable[str]) -> str | None:
    """One enum value, or ``None`` rather than a guess.

    Unlike the classification enums in :mod:`worker.analysis`, there is no
    sensible fallback here: a sentiment defaulted to "neutral" would be
    indistinguishable from a measured one, and it would be charted.
    """
    return value if value in tuple(allowed) else None
