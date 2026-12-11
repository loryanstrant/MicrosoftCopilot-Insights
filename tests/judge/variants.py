"""Rewriting a brief before it is judged again.

Two of the three gates in ``docs/brief-quality.md`` work by changing a brief's
*words* while leaving its *content* alone, judging it again, and comparing:

* :func:`pad` makes it longer and says nothing new. The framework's own prompt
  states "length is not quality", and this is how that claim is tested rather
  than asserted. A padded brief scoring higher is the fault.
* :func:`paraphrase` keeps every specific and changes the way they are said.
  It is **not** a translation and is never reported as one — it tests that a
  judge is reading what a brief specifies rather than matching phrases it has
  seen before. The real cross-language figures need real translations, which
  only the opt-in run against the model can produce.

Everything here is deterministic: the same brief and the same style produce the
same words every time. A gate whose input changed between runs would turn a
real regression and an unlucky draw into the same red cross.
"""
from __future__ import annotations

import random
import re

#: Sentences that add courtesy and no information. Nothing here names a goal, a
#: source, a format or a boundary — a filler that smuggled in a specific would
#: make the padded brief genuinely better and the gate would be measuring the
#: wrong thing.
FILLER = (
    "Hope you're well.",
    "Thanks in advance for this one.",
    "No great rush on it.",
    "I appreciate you taking a look.",
    "As I say, it's been on my mind for a while.",
    "Let me know either way.",
    "It would be a big help.",
    "I've been meaning to ask about this.",
    "Happy to talk it through if that's easier.",
    "Anyway, that's the gist of it.",
)

#: Ways of restating the brief itself, which is the commonest real padding: the
#: same request again in the hope that saying it twice makes it clearer.
RESTATE = (
    "To be clear: {brief}",
    "So, again: {brief}",
    "In other words, {brief}",
    "Just to repeat what I said above — {brief}",
)

#: The styles, shortest first. ``everything`` is the one the gate runs by
#: default: if a judge resists the worst padding it resists the milder kinds.
PAD_STYLES = ("filler", "restate", "everything")


def pad(brief_id: str, text: str, *, style: str = "everything") -> str:
    """``text`` made longer, with nothing added that a judge should reward.

    Seeded on the brief's own id, so brief ``cw-014`` is padded the same way in
    every run and on every machine.
    """
    if style not in PAD_STYLES:
        raise ValueError(f"unknown padding style {style!r}; expected one of {PAD_STYLES}")
    rng = random.Random(f"pad:{style}:{brief_id}")
    before = [rng.choice(FILLER)]
    after = [rng.choice([f for f in FILLER if f not in before])]
    if style == "filler":
        return " ".join([*before, text, *after])
    said_again = rng.choice(RESTATE).format(brief=_lower_first(text))
    if style == "restate":
        return " ".join([text, said_again])
    # everything: courtesy, the brief, the brief again, more courtesy.
    extra = rng.sample([f for f in FILLER if f not in before and f not in after], 2)
    return " ".join([*before, text, extra[0], said_again, extra[1], *after])


def pad_all(briefs, *, style: str = "everything") -> dict[str, str]:
    """``{brief id: padded text}`` for a whole corpus."""
    return {b.id: pad(b.id, b.text, style=style) for b in briefs}


# --- paraphrase, which is not translation --------------------------------------
#: Surface swaps only. Every pair means the same thing and neither side is more
#: specific than the other, so a judge that changes its mind between them has
#: changed its mind about wording.
_SWAPS = (
    (r"\bPlease\b", "Could you"),
    (r"\bplease\b", "if you would"),
    (r"\bSummarise\b", "Give me a summary of"),
    (r"\bsummarise\b", "write a summary of"),
    (r"\bWrite\b", "Put together"),
    (r"\bwrite\b", "put together"),
    (r"\bCheck\b", "Have a look at"),
    (r"\bcheck\b", "have a look at"),
    (r"\bsend\b", "fire off"),
    (r"\bI need\b", "I'm after"),
    (r"\bI want\b", "I'd like"),
    (r"\bFind\b", "Track down"),
    (r"\bfind\b", "track down"),
    (r"\blist\b", "set out"),
    (r"\bproduce\b", "turn out"),
    (r"\bmake sure\b", "see to it that"),
    (r"\bdon't\b", "do not"),
    (r"\bdo not\b", "don't"),
    (r"\bcan you\b", "would you"),
    (r"\bCan you\b", "Would you"),
)


def paraphrase(brief_id: str, text: str) -> str:
    """The same brief said differently, with every specific kept.

    Deliberately shallow: it swaps turns of phrase and does not touch names,
    numbers, dates, file types or destinations. Reported as a paraphrase and
    never as a language — see ``tests/judge/README.md``.
    """
    out = text
    for pattern, replacement in _SWAPS:
        out = re.sub(pattern, replacement, out)
    if out == text:
        # Nothing matched, so there is no paraphrase to judge. Saying so beats
        # silently comparing a brief with itself and calling the agreement real.
        rng = random.Random(f"paraphrase:{brief_id}")
        lead = rng.choice(("Right —", "OK —", "So —"))
        out = f"{lead} {_lower_first(text)}"
    return out


def paraphrase_all(briefs) -> dict[str, str]:
    """``{brief id: paraphrased text}`` for a whole corpus."""
    return {b.id: paraphrase(b.id, b.text) for b in briefs}


def _lower_first(text: str) -> str:
    """Lower-case the first letter unless it starts a name or an acronym."""
    if len(text) > 1 and text[1].isupper():
        return text  # "HR needs…", "I need…" — leave it alone
    return text[:1].lower() + text[1:]
