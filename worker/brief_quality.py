"""The brief-quality framework: GCSE plus three delegation levers.

Specified in ``docs/brief-quality.md`` (issue #6), built in issue #17. One
framework judges every brief a person writes, whether they typed it into chat
or handed it to Cowork.

What the model is asked for, and what this module works out instead, is the
whole point:

* **The model judges.** For each lever it says whether the task needed it, what
  in the brief covers it, and answers three yes/no checks about that cover.
* **The code calculates.** The 0-3 rating is the number of checks passed in
  order; the score out of 10 is arithmetic over the levers that applied; the
  weakest lever is the lowest of them. A model is never asked for a number it
  would have to do arithmetic to produce (``AGENTS.md``: *measured, not
  invented*).

Guardrails is the one lever whose applicability is not the model's to decide:
a brief needs boundaries when the task reaches outside, and whether it reached
outside is a fact in the Purview audit log. :func:`guardrails_apply` reads it
from there. Because that decision is part of what the model is shown, a late
audit record changes the input hash and the task is judged again.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

#: The framework these results were produced under. Scores are not comparable
#: across versions, so every row records the version that made it and the
#: pages start their trends again when it changes.
FRAMEWORK_VERSION = 1

#: Every lever, in the order they are shown and in the order ties are broken.
LEVERS = ("goal", "context", "sources", "expectation", "deliverable", "guardrails", "done_criteria")

#: Chat prompts are never marked down for the three delegation levers — nothing
#: is being delegated, so there is no artefact, no boundary and no finish line.
CHAT_LEVERS = ("goal", "context", "sources", "expectation")
COWORK_LEVERS = LEVERS

#: A vague goal sinks a brief further than a missing destination does.
WEIGHTS = {lever: (2 if lever == "goal" else 1) for lever in LEVERS}

#: The three yes/no checks, in the order they are applied. They are cumulative:
#: the rating is how many of them are true *in a row*, so a lever cannot be
#: "actionable" without being "present".
CHECKS = ("present", "specific", "actionable")
MAX_RATING = len(CHECKS)


def levers_for_mode(mode: str) -> tuple[str, ...]:
    """Which levers can apply at all. Decided by code, never by the model."""
    return COWORK_LEVERS if mode == "cowork" else CHAT_LEVERS


# --- what the code works out ---------------------------------------------------
def rating(checks: dict[str, Any]) -> int:
    """0-3, from the checks passed in order.

    0 needed but absent · 1 present but vague · 2 adequate · 3 specific and
    actionable. Cumulative on purpose: a model that answers "not present, but
    actionable" has contradicted itself, and the first ``False`` is the honest
    reading of that answer.
    """
    total = 0
    for check in CHECKS:
        if not bool(checks.get(check)):
            break
        total += 1
    return total


def brief_score(ratings: dict[str, int | None]) -> int | None:
    """Score out of 10 over the levers that applied.

    ``1 + 9 × Σ(weight × rating) ÷ Σ(weight × 3)``, so full marks on everything
    that applied is 10 and nothing at all is 1. A lever that did not apply is
    ``None`` and is left out of both sums, which is why a one-line question
    with a clear goal can still score 10.
    """
    applied = [(r, WEIGHTS[lever]) for lever, r in ratings.items() if r is not None and lever in WEIGHTS]
    if not applied:
        return None
    earned = sum(r * w for r, w in applied)
    possible = sum(MAX_RATING * w for _, w in applied)
    return max(1, min(10, int(1 + 9 * earned / possible + 0.5)))


def levers_applied(ratings: dict[str, int | None]) -> int:
    return sum(1 for r in ratings.values() if r is not None)


def weakest_lever(ratings: dict[str, int | None]) -> str | None:
    """The applied lever whose improvement would help most, or ``None`` when
    every one of them is already specific and actionable. Ties go to the
    earliest lever, which puts Goal first — it is worth double."""
    low = {lever: r for lever, r in ratings.items() if r is not None and r < MAX_RATING}
    if not low:
        return None
    floor = min(low.values())
    for lever in LEVERS:
        if low.get(lever) == floor:
            return lever
    return None


# --- the one applicability decision that is not the model's --------------------
#: Verbs that mean the task reached outside itself. A brief that only reads
#: needs no boundaries; one that sends, shares or deletes does.
_OUTWARD_VERBS = frozenset(
    {"send", "sends", "reply", "replies", "forward", "forwards", "post", "posts",
     "share", "shares", "invite", "invites", "delete", "deletes", "remove", "removes"}
)
_WORDS = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")


def _words(name: str | None) -> set[str]:
    return {w.lower() for w in _WORDS.findall(name or "")}


def reaches_outside(names: Iterable[str | None]) -> bool:
    return any(_words(name) & _OUTWARD_VERBS for name in names)


def guardrails_apply(*, approval_actions: Iterable[str | None], tool_names: Iterable[str | None]) -> bool:
    """Whether this task needed boundaries, read from what it actually did.

    ``docs/brief-quality.md``: Guardrails applies to a Cowork task only when it
    sends, deletes, shares or reaches external people, and that is decided in
    code from the Purview audit log rather than by the judge — a model asked
    "did this need guardrails?" will say yes to almost anything.

    An empty audit record means no evidence of reaching outside, which is the
    same answer as a read-only task: not applicable. Purview can lag by a day,
    so when the record does arrive this flips, the input hash changes, and the
    task is judged again.
    """
    return reaches_outside(approval_actions) or reaches_outside(tool_names)


# --- what the model is asked ---------------------------------------------------
_LEVER_GUIDE = {
    "goal": (
        "the action or question being asked for",
        "present: the brief asks for something. specific: it is clear what is wanted, not just a topic. "
        "actionable: a capable assistant could start without asking what you meant.",
    ),
    "context": (
        "why it is needed, who is involved, the situation",
        "present: there is some background. specific: it names the situation or the audience. "
        "actionable: the background would change how the work is done. A persona or role counts here.",
    ),
    "sources": (
        "which files, emails, meetings, people or web pages to use, or samples to imitate",
        "present: somewhere to look is mentioned. specific: it is a particular place, period or set of material. "
        "actionable: it could be found without guessing. Examples to imitate count here.",
    ),
    "expectation": (
        "what the content itself should be like: audience, tone, length, structure",
        "present: the brief says something about the shape of the result. specific: it names a concrete property. "
        "actionable: two people following it would produce a similar shape. In chat, a format request counts here.",
    ),
    "deliverable": (
        "the artefact and where it goes: file type, recipients, channel, save location",
        "present: an artefact or destination is mentioned. specific: the type and the place are both clear. "
        "actionable: the result could be put there without asking.",
    ),
    "guardrails": (
        "boundaries: what not to touch, who must not receive it, scope or effort limits, when to check back",
        "present: a limit is stated. specific: it names what is out of bounds or who must approve. "
        "actionable: it would stop a genuine mistake, not merely sound cautious.",
    ),
    "done_criteria": (
        "how Cowork knows it has finished",
        "present: a finish line is stated. specific: it is checkable rather than a feeling. "
        "actionable: it says what to do if there is nothing to find.",
    ),
}

#: Fixed worked examples, held as data rather than prose so the scores quoted in
#: the prompt are the ones this module's own arithmetic produces. A test
#: recomputes every one of them, so the anchors can never drift away from the
#: formula they are meant to anchor.
#:
#: They exist to pin the two failure modes the research warns about: marking a
#: short brief down for being short, and marking a long one up for being long.
#: Every one is fictional. ``None`` means the lever did not apply.
EXAMPLES: tuple[tuple[str, dict[str, int | None], str], ...] = (
    (
        "How many purchase orders are still open?",
        {"goal": 3},
        "A short brief is not a bad brief. Nothing else would have helped.",
    ),
    (
        "Can you look into the thing we discussed and come back to me?",
        {"goal": 1, "context": 1},
        "Both are present and neither is specific.",
    ),
    (
        "I need a summary.",
        {"goal": 1, "context": 0, "sources": 0, "expectation": 0},
        "Needed everywhere, given nowhere.",
    ),
    (
        "Summarise the attached supplier contract in one page for a non-lawyer, flagging "
        "anything about termination or price rises.",
        {"goal": 3, "sources": 3, "expectation": 3},
        "Twenty-six words, full marks.",
    ),
    (
        "[400 words restating the company's background three times, never saying what to produce]",
        {"goal": 0, "context": 3},
        "Excellent context, no goal. Padding must never raise a rating.",
    ),
    (
        "Each Monday, check the shared mailbox for new tenders, put the ones closing within "
        "30 days in a table in the team channel, don't reply to any of them, and tell me if "
        "there are none.",
        {"goal": 3, "sources": 3, "expectation": 2, "deliverable": 3, "guardrails": 3, "done_criteria": 3},
        "Guardrails applies because it works a mailbox; it is covered by 'don't reply'.",
    ),
    (
        "Email everyone on the project list the new schedule.",
        {"goal": 3, "sources": 1, "deliverable": 2, "guardrails": 0},
        "It sends mail and sets no limits, so guardrails applies and is absent.",
    ),
    (
        "Research our competitors and write something up.",
        {"goal": 1, "sources": 0, "expectation": 0, "deliverable": 0},
        "Vague all the way down.",
    ),
)


def _render_examples(mode: str) -> str:
    """The worked examples, with each score recomputed from its own ratings."""
    allowed = set(levers_for_mode(mode))
    lines = ["WORKED EXAMPLES — judge these the same way every time."]
    n = 0
    for brief, ratings, note in EXAMPLES:
        if not set(ratings) <= allowed:
            continue  # a Cowork example has nothing to teach a chat prompt
        n += 1
        said = ", ".join(f"{lever} {ratings[lever]}" for lever in LEVERS if lever in ratings)
        skipped = [lever for lever in allowed if lever not in ratings]
        if skipped:
            said += "; not applicable: " + ", ".join(lever for lever in LEVERS if lever in skipped)
        lines.append(f'{n}. "{brief}" — {said}. Score {brief_score(dict(ratings))}. {note}')
    return "\n".join(lines)


def judge_guide(mode: str) -> str:
    """The levers section of the judge prompt, for the mode being judged."""
    levers = levers_for_mode(mode)
    # Named so a chat prompt is never told to look for Cowork. The Cowork
    # wording stays byte-for-byte what it was: the judge prompt is part of
    # every analysis's input hash, so a single changed character would re-send
    # every Cowork task in the tenant and bill for answers it already has.
    assistant = "Cowork" if mode == "cowork" else "Copilot"
    lines = [
        f"BRIEF QUALITY — judge the person's words only. Never mark a brief down because {assistant} "
        "misunderstood it, failed, or gave a wrong answer: that is the outcome, not the brief.",
        "",
        f"These levers can apply to this task: {', '.join(levers)}.",
        "For each one, in this order:",
        "- applies: did this task genuinely need it? Decide this BEFORE you look at how well it was covered. "
        "Ask whether a capable assistant would truly have done better with it, not whether the brief mentioned it. "
        "goal always applies. When a lever does not apply, give the reason, set all three checks to false and leave tip empty.",
        "- reason: one short sentence. When the lever applies, why it was needed; when it does not, why not.",
        "- quote: the words from the brief that cover this lever, quoted exactly, or an empty string when there are none.",
        "- present, specific, actionable: three yes/no checks, in that order. They are cumulative — if present is "
        "false the other two must be false too. Never answer them for a lever that does not apply.",
        "- tip: one sentence addressed to the person ('you') naming the single change that would most improve this "
        "lever, or an empty string when it is already specific and actionable.",
        "",
        "What each lever means, and what each check asks:",
    ]
    for lever in levers:
        what, checks = _LEVER_GUIDE[lever]
        lines.append(f"- {lever} — {what}. {checks}")
    # The no-double-counting rules only mention levers this mode has. Naming a
    # lever a chat prompt is never judged on invites the model to look for it.
    rules = ["Do not double-count."]
    if "deliverable" in levers:
        rules.append(
            "Deliverable is WHAT artefact and WHERE it goes; expectation is what the content is LIKE."
        )
    else:
        rules.append("Expectation is what the content is LIKE: audience, tone, length, structure.")
    rules.append("Examples belong to sources; a role or persona belongs to context.")
    if "guardrails" in levers:
        rules.append("Approval points and effort limits belong to guardrails.")
    lines += [
        "",
        " ".join(rules),
        "",
        "LENGTH IS NOT QUALITY. A one-line question with a clear goal is an excellent brief. A long brief that "
        "repeats itself is not a good one. Judge what is specified, never how much was typed.",
        "",
        _render_examples(mode),
    ]
    return "\n".join(lines)


def _lever_schema() -> dict[str, Any]:
    #: ``quote`` rather than ``evidence`` on purpose: it holds the person's own
    #: words, and ``api/redact.py`` hides wording by field name, where
    #: ``evidence`` already means a Finding's or an Opportunity's counts — which
    #: an organisation viewer is meant to see. One name, one meaning.
    props: dict[str, Any] = {
        "applies": {"type": "boolean"},
        "reason": {"type": "string"},
        "quote": {"type": "string"},
        **{check: {"type": "boolean"} for check in CHECKS},
        "tip": {"type": "string"},
    }
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def lever_properties(mode: str) -> dict[str, Any]:
    """The per-lever part of the structured-output schema."""
    return {lever: _lever_schema() for lever in levers_for_mode(mode)}


# --- the model's answer → ratings ----------------------------------------------
def read_levers(
    result: dict[str, Any], *, mode: str, guardrails_needed: bool | None = None
) -> tuple[dict[str, int | None], dict[str, Any]]:
    """Ratings per lever, and the detail kept behind them.

    Returns ``(ratings, detail)``. ``ratings`` has an entry for every lever this
    mode allows — ``None`` where it did not apply — and nothing for the levers
    the mode never offered. ``detail`` is what is shown when somebody asks why,
    so it keeps the model's reason, the words it quoted and its three answers.

    Two applicability answers are overruled here: goal always applies, and
    guardrails is whatever the audit log said when the caller worked it out.
    """
    ratings: dict[str, int | None] = {}
    detail: dict[str, Any] = {}
    for lever in levers_for_mode(mode):
        raw = result.get(lever)
        raw = raw if isinstance(raw, dict) else {}
        applies = bool(raw.get("applies"))
        if lever == "goal":
            applies = True
        elif lever == "guardrails" and guardrails_needed is not None:
            applies = guardrails_needed
        checks = {check: bool(raw.get(check)) for check in CHECKS}
        value = rating(checks) if applies else None
        ratings[lever] = value
        detail[lever] = {
            "applies": applies,
            "rating": value,
            "reason": str(raw.get("reason") or "").strip()[:300],
            "quote": str(raw.get("quote") or "").strip()[:300],
            **({check: checks[check] for check in CHECKS} if applies else {}),
            "tip": (str(raw.get("tip") or "").strip()[:300] if applies else ""),
        }
    return ratings, detail
