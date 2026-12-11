"""Hide prompt and response wording from organisation viewers without the role.

Issue #4: reading what other people typed, and what Copilot answered, is its own
permission (:func:`api.auth.can_read_prompts`). The organisation view keeps
everything else: scores, labels, use cases and the model-written, de-identified
summary and tip.

The redaction is by field, on the responses of the organisation endpoints that
carry wording. It is deliberately a list of field names rather than a guess at
which strings look like prompts, so a new field that carries wording has to be
added here on purpose; ``tests/test_prompt_reader.py`` pins the endpoints.

Hidden wording comes back as ``null`` and the page explains the gap itself, from
the ``text_hidden`` flag and the counts beside it (issue #19,
``docs/specs/access-model.md``). The prompt, response and word counts are
never redacted: how much was said is not what was said, and a locked panel that
can say "4 prompts, 4 responses" is worth more than a blank one.
"""
from __future__ import annotations

from typing import Any

#: Fields that carry a person's own wording, at any depth in a response.
#: ``title`` is a conversation's opening prompt, truncated; ``brief`` a schedule's;
#: ``example_briefs`` the verbatim first prompts of up to three people, kept in
#: an opportunity's evidence so the model can see what the use case looks like
#: in practice (``worker/opportunities.py``). Nested inside a JSON blob whose
#: other keys are counts, which is exactly why the walk goes to any depth.
#:
#: A ``title`` key anywhere in a response IS a person's truncated opening
#: prompt, and nothing else is allowed to use that name. A Finding's heading
#: (one of seven hard-coded labels from ``worker/derive.py``) and an
#: Opportunity's heading (a model-written, de-identified phrase that
#: ``docs/specs/access-model.md`` says an organisation viewer is meant to see)
#: are system- or model-written, not anyone's wording, so they are returned as
#: ``headline`` instead — precisely so that ``title`` keeps meaning only one
#: thing and this list never has to learn to tell them apart (issue #19).
#:
#: ``quote`` is the same story as ``title``: each lever's judgement keeps the
#: words from the brief that covered it (``worker/brief_quality.py``), nested
#: inside ``lever_detail`` beside the reason, the three checks and the tip. It
#: is called ``quote`` and not ``evidence`` precisely so it lands here — a
#: Finding's and an Opportunity's ``evidence`` are counts an organisation viewer
#: is meant to see, and one name must not mean both.
WORDING_FIELDS = frozenset({"text", "title", "brief", "example_briefs", "quote"})

#: The stronger rewritten brief keeps the person's specifics, so it is shown
#: only to its owner, never on an organisation page, whatever the role.
OWNER_ONLY_FIELDS = frozenset({"better_prompt"})


def _walk(value: Any, hide: frozenset[str]) -> Any:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            # A hidden field comes back null, never a stand-in string. A string
            # would be indistinguishable from wording somebody actually typed:
            # it sorts, searches, truncates and gets exported as if it were real
            # text, and it says nothing the page can't say better itself. The
            # page explains the gap from ``text_hidden`` and the counts beside
            # it (issue #19, docs/specs/access-model.md).
            out[key] = None if key in hide else _walk(item, hide)
        return out
    if isinstance(value, list):
        return [_walk(v, hide) for v in value]
    return value


def for_org_viewer(payload: Any, *, can_read_prompts: bool) -> Any:
    """An organisation response as this viewer may see it.

    Owner-only fields are always removed; wording is removed unless the viewer
    is a prompt reader. ``text_hidden`` tells the page which happened, and is
    present either way — a page can't be asked to tell "not hidden" from "this
    endpoint forgot to say".
    """
    hide = OWNER_ONLY_FIELDS if can_read_prompts else (OWNER_ONLY_FIELDS | WORDING_FIELDS)
    out = _walk(payload, hide)
    hidden = not can_read_prompts
    if isinstance(out, dict):
        out = {**out, "text_hidden": hidden}
    elif isinstance(out, list):
        # A list response has no envelope to carry the flag, and wrapping one in
        # an object would change the shape every caller already reads, so each
        # row carries it. The rows are what a page renders a locked panel from.
        out = [{**row, "text_hidden": hidden} if isinstance(row, dict) else row for row in out]
    return out
