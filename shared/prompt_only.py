"""The prompts-only retention rule, in one place.

This product keeps what a person asked Copilot and never what Copilot replied
(``docs/specs/prompts-only-retention.md``). The rule is enforced at four points
— the ingest transform, the write guard in :mod:`worker.ingest`, a database
``CHECK`` constraint on ``messages``, and the source-evidence filter below — and
all four read their vocabulary from this module so there is one definition of
"is this a prompt" to audit rather than four that can drift apart.

Every function here is a pure function of its inputs (no I/O, no clock, no
globals), so the rules can be pinned down with small JSON fixtures.
"""
from __future__ import annotations

from collections.abc import Iterable
from copy import deepcopy
from typing import Any, Literal

#: The Graph interaction type this product retains. The reply type —
#: ``aiResponse`` — is deliberately not named as a constant anywhere that
#: persists data: there is no code path that stores one.
PROMPT_INTERACTION = "userPrompt"

#: Interaction types seen in collected evidence that are not a user prompt.
#: Used only to recognise and drop them, never to store one.
NON_PROMPT_INTERACTIONS = frozenset({"aiResponse"})

#: What a non-prompt reference is called in the usage-evidence vocabulary
#: (``shared.usage_facts``). Audit evidence carries an opaque interaction id and
#: a prompt/not-prompt flag with no wording attached, so a reference to one is
#: still worth recording: two sources disagreeing about whether the same
#: interaction was a prompt is what quarantines an identity. The word
#: "response" is not used, because nothing here is a stored response.
NOT_PROMPT = "not_prompt"

#: Recognised wording-field labels, used in count-only diagnostics. Retention
#: is governed by the typed metadata schemas below, not this list or a length
#: threshold. Unknown diagnostic field names are never echoed.
AUDIT_TEXT_FIELDS = frozenset(
    {
        "answer",
        "answertext",
        "body",
        "completion",
        "content",
        "message",
        "messagebody",
        "messagetext",
        "output",
        "prompt",
        "prompttext",
        "reply",
        "response",
        "responsetext",
        "text",
    }
)

# Inspection threshold only: retention never depends on text length.
LONG_TEXT_CHARS = 200

# Audit retention is a typed projection, not a recursive key-name or length
# filter. A permitted metadata key is meaningful only at its declared path.
_STRING = "string"
_BOOL = "boolean"
_AGENT_FIELDS = {
    key: _STRING for key in
    ("AppIdentity", "AppHost", "AgentId", "AgentName", "AgentVersion")
}
_MESSAGE_METADATA = {
    "Id": _STRING, "ThreadId": _STRING, "isPrompt": _BOOL, "isResponse": _BOOL,
}
_EVENT_METADATA = {
    **_AGENT_FIELDS,
    "ThreadId": _STRING,
    "Messages": [_MESSAGE_METADATA],
    "AISystemPlugin": [{"Id": _STRING, "Name": _STRING}],
    "ModelTransparencyDetails": [{"ModelName": _STRING, "ModelProviderName": _STRING}],
    "AccessedResources": [{"Id": _STRING, "Name": _STRING, "Type": _STRING}],
}
_AUDIT_METADATA = {
    **_AGENT_FIELDS,
    **{key: _STRING for key in (
        "Id", "OrganizationId", "UserKey", "UserId", "CreationTime", "Operation", "Workload",
    )},
    "CopilotEventData": _EVENT_METADATA,
}
_ENVELOPE_METADATA = {
    **{key: _STRING for key in (
        "id", "userId", "userPrincipalName", "createdDateTime", "operation",
    )},
    "auditData": _AUDIT_METADATA,
}


class PromptOnlyViolation(ValueError):
    """A write was offered something that is not a user prompt.

    Raised rather than silently filtered, so a caller with a bug fails loudly
    instead of appearing to collect successfully. Its message carries kinds and
    counts only, never a row, an id or any text.
    """


def is_prompt_envelope(raw: Any) -> bool:
    """Is this raw Graph interaction a user prompt?

    Anything that is not a mapping, carries no interaction type, or carries one
    other than ``userPrompt`` is not a prompt. Unknown types fail closed: an
    interaction type Microsoft adds tomorrow is not retained until somebody has
    looked at what it contains.
    """
    if not isinstance(raw, dict):
        return False
    return raw.get("interactionType") == PROMPT_INTERACTION


def prompt_envelopes(records: Iterable[Any]) -> list[Any]:
    """Keep only the user prompts out of a batch of raw interactions.

    Applied *before* any write that persists raw envelopes — source records and
    read staging — so a reply is never stored even transiently.
    """
    return [raw for raw in records if is_prompt_envelope(raw)]


def _has_prompt_record(node: Any) -> bool:
    if isinstance(node, dict):
        if node.get("interactionType") == PROMPT_INTERACTION or node.get("role") == "user" or node.get("kind") in ("prompt", "userPrompt"):
            return True
        return any(_has_prompt_record(value) for value in node.values())
    return isinstance(node, list) and any(_has_prompt_record(value) for value in node)


def _validate_prompt_metadata(node: Any) -> None:
    """Refuse untyped response copies rather than guessing what to erase.

    A user's own body is opaque wording and can legitimately quote an answer.
    Response-like metadata outside it is not a supported prompt envelope.
    """
    if isinstance(node, dict):
        if node.get("interactionType") == "aiResponse":
            if any(_has_prompt_record(value) for value in node.values()):
                raise PromptOnlyViolation("A response contains nested prompt records")
            return
        if node.get("role") == "assistant" or node.get("kind") in ("response", "aiResponse"):
            raise PromptOnlyViolation("Unmarked response metadata requires inspection")
        is_prompt = node.get("interactionType") == PROMPT_INTERACTION
        for key, value in node.items():
            if is_prompt and key == "body":
                continue
            name = key.casefold().replace("_", "") if isinstance(key, str) else ""
            if name in {"response", "responsetext", "responsebody", "interveningresponse", "airesponse",
                        "answer", "answertext", "reply", "replytext", "replybody"}:
                raise PromptOnlyViolation("Response-like side fields require inspection")
            _validate_prompt_metadata(value)
    elif isinstance(node, list):
        for value in node:
            _validate_prompt_metadata(value)


def retained_envelope(raw: Any) -> Any:
    """The form of a prompt envelope this product persists.

    One definition shared by the ``messages.raw_json`` column and the usage
    source records, so the two never hold different versions of the same
    interaction — their fingerprints are computed over this.
    """
    _validate_prompt_metadata(raw)
    cleaned, _ = drop_response_interactions(raw)
    return cleaned


def retained_envelopes(records: Iterable[Any]) -> list[Any]:
    """Filter a batch to user prompts and reduce each to its retained form."""
    return [retained_envelope(raw) for raw in prompt_envelopes(records)]


def _walk(node: Any, strip: frozenset[str] | None, counts: dict[str, int],
          *, min_chars: int | None, remove_long: bool = False,
          allowed: frozenset[str] = frozenset()) -> Any:
    """Rebuild ``node``, optionally dropping named keys and counting fields.

    Two independent rules, both counted into ``counts`` by field name:
    ``strip`` names always come out, and a string of ``min_chars`` or more
    whose key is not in ``allowed`` comes out too when ``remove_long`` is set
    (and is merely counted when it is not).
    """
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, value in node.items():
            name = key.lower() if isinstance(key, str) else ""
            known = set(_ENVELOPE_METADATA) | set(_AUDIT_METADATA) | set(_EVENT_METADATA)
            known |= set(_MESSAGE_METADATA) | {"Name", "Type", "ModelName", "ModelProviderName"}
            label = str(key) if key in known or name in AUDIT_TEXT_FIELDS else "unrecognised_field"
            if strip is not None and name in strip:
                counts[label] = counts.get(label, 0) + 1
                continue
            if (
                min_chars is not None
                and isinstance(value, str)
                and len(value) >= min_chars
                and name not in allowed
            ):
                counts[label] = counts.get(label, 0) + 1
                if remove_long:
                    continue
            out[key] = _walk(value, strip, counts, min_chars=min_chars,
                             remove_long=remove_long, allowed=allowed)
        return out
    if isinstance(node, list):
        return [_walk(item, strip, counts, min_chars=min_chars,
                      remove_long=remove_long, allowed=allowed) for item in node]
    return node


_DROP = object()


def _metadata_projection(node: Any, schema: Any, counts: dict[str, int]) -> Any:
    """Copy declared metadata only; unknown keys and wrong types fail closed."""
    if node is None:
        return None
    if schema == _STRING:
        return node if isinstance(node, str) else _DROP
    if schema == _BOOL:
        return node if type(node) is bool else _DROP
    if isinstance(schema, dict) and isinstance(node, dict):
        result = {}
        for key, value in node.items():
            # Do not echo arbitrary field names into persisted diagnostics: a
            # malformed key may itself contain interaction wording.
            label = key if key in schema or key in AUDIT_TEXT_FIELDS else "unrecognised_field"
            if key not in schema:
                counts[label] = counts.get(label, 0) + 1
                continue
            projected = _metadata_projection(value, schema[key], counts)
            if projected is _DROP:
                counts[label] = counts.get(label, 0) + 1
            else:
                result[key] = projected
        return result
    if isinstance(schema, list) and isinstance(node, list):
        result = []
        for item in node:
            # Arrays hold metadata objects only, never free text or nulls.
            if not isinstance(item, dict):
                counts["invalid_metadata_item"] = counts.get("invalid_metadata_item", 0) + 1
                continue
            projected = _metadata_projection(item, schema[0], counts)
            if projected is not _DROP:
                result.append(projected)
        return result
    return _DROP


def strip_audit_text(
    payload: Any, *, scope: Literal["envelope", "audit", "event"] = "envelope",
) -> tuple[Any, dict[str, int]]:
    """Keep only explicitly supported audit metadata, never arbitrary fields.

    Defaults to a Graph audit envelope. Cleanup must explicitly name scope
    "audit" for auditData or "event" for an event object; input keys never
    decide the schema. Unknown fields are discarded
    at every level regardless of length. Strings are permitted only in named
    metadata slots (identifiers, app/tool/model names and file references);
    containers in those slots are rejected rather than recursively accepted.

    Metadata names and URLs can legitimately be long and are preserved without
    interpreting their wording. This is a schema boundary, not a detector that
    can identify a response deliberately put into a supported metadata slot.
    Prompt envelopes must instead use retained_envelopes: their body is kept.
    """
    schemas = {"envelope": _ENVELOPE_METADATA, "audit": _AUDIT_METADATA, "event": _EVENT_METADATA}
    if scope not in schemas:
        raise ValueError("Unknown audit metadata scope")
    counts: dict[str, int] = {}
    if not isinstance(payload, dict):
        return {}, {"invalid_audit_payload": 1}
    cleaned = _metadata_projection(payload, schemas[scope], counts)
    return cleaned, counts


def long_text_fields(payload: Any, *, min_chars: int = LONG_TEXT_CHARS) -> dict[str, int]:
    """Report which fields hold a long string, and how many do.

    Read-only, names only, and it reports the allowlisted identifiers and URLs
    too: this is the inspection the cleanup reports from, and "a long string is
    here" is a risk to look at by hand rather than a verdict.
    """
    counts: dict[str, int] = {}
    _walk(payload, None, counts, min_chars=min_chars)
    return counts


def drop_response_interactions(raw: Any) -> tuple[Any, int]:
    """Remove nested non-prompt interactions from a stored prompt envelope.

    A History envelope is the single interaction Graph sent, but a payload that
    was assembled elsewhere — an import, a replay, a hand-built fixture — can
    carry a reply nested inside it. Returns the cleaned payload and how many
    nested non-prompt interactions came out.

    The payload itself is never dropped, only things inside it:
    :func:`prompt_envelopes` is what decides whether the envelope is kept at
    all, and the two are applied together by :func:`retained_envelopes`.
    """
    removed = 0

    def clean(node: Any) -> Any:
        nonlocal removed
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for key, value in node.items():
                if node.get("interactionType") == PROMPT_INTERACTION and key == "body":
                    out[key] = deepcopy(value)
                    continue
                if isinstance(value, dict) and _is_non_prompt(value):
                    removed += 1
                    continue
                out[key] = clean(value)
            return out
        if isinstance(node, list):
            kept = []
            for item in node:
                if isinstance(item, dict) and _is_non_prompt(item):
                    removed += 1
                    continue
                kept.append(clean(item))
            return kept
        return node

    return clean(raw), removed


def _is_non_prompt(node: dict[str, Any]) -> bool:
    """A nested object that declares itself a non-prompt interaction."""
    return node.get("interactionType") == "aiResponse"
