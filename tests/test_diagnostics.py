"""What a failure is allowed to say, when the failure came from outside.

The thing under test is a refusal, not a formatter, so most of these plant a
canary — a sentence standing in for a prompt or a reply — somewhere a real
exception carries one, and then assert it is not in the label. A test that only
checked the happy shape of the label would pass just as well against
``str(exc)``, which is the code this replaced.

Why it is a privacy control at all: these labels go into
``conversation_analysis.error``, into ``job_runs.stats``, into
``ingest_state.detail`` and onto progress lines, which are read back on screen
days later. The old guard was ``str(exc)[:500]`` — a cap that keeps the
*beginning* of the text, which is where a quoted payload starts
(``docs/specs/prompts-only-retention.md`` → *Diagnostics*).
"""
from __future__ import annotations

import json

import pytest

from shared.diagnostics import code_of, machine_code, safe_error, status_of

#: Stands in for the thing that must never survive: a sentence, as a person
#: would have typed it, long enough that a length cap would keep all of it.
CANARY = "Draft a reply to the Henderson tender about the fictional overrun"


class _Refused(RuntimeError):
    """Shaped like the errors this codebase raises: a message plus the facts."""

    def __init__(self, message: str, *, status_code=None, code=None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class _Response:
    """Shaped like the response an SDK hangs off its own exception."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class _FromSdk(Exception):
    def __init__(self, message: str, response) -> None:
        super().__init__(message)
        self.response = response


def test_the_exceptions_own_words_are_never_in_the_label():
    """The whole point, stated as one assertion.

    ``status`` and ``code`` are kept precisely so this is affordable: the label
    still says which failure it was.
    """
    label = safe_error(_Refused(f"400: {{'prompt': '{CANARY}'}}", status_code=400))
    assert CANARY not in label
    assert label == "_Refused http_400"


def test_a_label_is_built_from_the_three_things_that_are_not_prose():
    assert safe_error(
        _Refused(CANARY, status_code=429, code="content_filter")
    ) == "_Refused http_429 content_filter"


def test_an_exception_carrying_nothing_still_says_something():
    """A blank error on a failed run reads as "no error", which is a lie.

    The class name is always available, so there is always a label.
    """
    assert safe_error(RuntimeError(CANARY)) == "RuntimeError"
    assert safe_error(ValueError()) == "ValueError"


def test_the_same_failure_twice_is_the_same_label():
    """Deterministic, because these get counted.

    ``worker/backfill.py`` de-duplicates its errors to one line per *kind* of
    failure. Under ``str(exc)`` two 403s with different ids in the body were two
    kinds; now they are one, which is what that code always claimed to do.
    """
    first = safe_error(_Refused("403 for user 0e1b", status_code=403, code="denied"))
    second = safe_error(_Refused("403 for user 77ac", status_code=403, code="denied"))
    assert first == second == "_Refused http_403 denied"


# --- the code has to be a code ----------------------------------------------
@pytest.mark.parametrize(
    "value",
    [
        "Authorization_RequestDenied",
        "usageDataUnavailable",
        "content_filter",
        "resyncRequired",
        "model.not-found",
        "Microsoft.Graph:TooManyRequests",
    ],
)
def test_the_codes_the_services_really_send_are_kept(value):
    """The supported vocabulary includes control-flow codes and known labels.

    It is not a claim that every possible service code is catalogued. Unknown
    values are deliberately omitted rather than treated as safe wording.
    """
    assert machine_code(value) == value


@pytest.mark.parametrize(
    "value",
    [
        CANARY,
        "403 Forbidden: the user asked about the Henderson tender",
        "denied because " + CANARY,
        "",
        "   ",
        "a" * 65,
        "has space",
        "ends.with.a.sentence and then more words",
        "1_leading_digit",
    ],
)
def test_anything_that_is_not_one_identifier_is_dropped(value):
    """Including a code field with a sentence in it.

    The field is only as narrow as whoever filled it in, and a service that
    answers with prose there contributes nothing rather than contributing the
    prose. The length bound is what makes that true of a long identifier-shaped
    string as well.
    """
    assert machine_code(value) is None


@pytest.mark.parametrize("value", [None, 403, 4.5, True, ["denied"], {"code": "denied"}])
def test_a_code_that_is_not_a_string_is_dropped(value):
    """A JSON body can put anything in that field, including a nested object."""
    assert machine_code(value) is None


def test_a_dropped_code_takes_nothing_of_itself_into_the_label():
    exc = _Refused("whatever", status_code=500, code=f"failed: {CANARY}")
    label = safe_error(exc)
    assert label == "_Refused http_500"
    assert "Henderson" not in label and "failed" not in label


# --- the status, across the three shapes it arrives in -----------------------
def test_the_status_is_found_wherever_the_library_put_it():
    """Our own errors, the model SDK's, and one hung off a response object."""
    assert status_of(_Refused("x", status_code=404)) == 404

    class _Ours(Exception):
        status = 502

    assert status_of(_Ours()) == 502
    assert status_of(_FromSdk(CANARY, _Response(429))) == 429
    assert status_of(RuntimeError("500 Internal Server Error")) is None


def test_a_status_that_is_not_a_status_is_dropped():
    """``True`` is the one that matters.

    ``isinstance(True, int)`` is true in Python, so a flag called something like
    ``status`` would otherwise be published as ``http_1``, which is a fact about
    nothing.
    """
    for value in (True, False, 0, 99, 600, "403", None, 403.0):
        assert status_of(_Refused("x", status_code=value)) is None, value


def test_the_sdks_own_attribute_names_are_both_read():
    """``error_code`` is ours; ``code`` is the model SDK's."""

    class _Both(Exception):
        error_code = "Authorization_RequestDenied"
        code = "content_filter"

    assert code_of(_Both()) == "Authorization_RequestDenied"

    class _Theirs(Exception):
        code = "content_filter"

    assert code_of(_Theirs()) == "content_filter"
    assert code_of(RuntimeError(CANARY)) is None


# --- the shapes the real callers actually hand it ----------------------------
def test_a_graph_refusal_keeps_its_status_and_its_code_and_loses_its_body():
    """The site this exists for.

    ``worker/graph.py`` raises this for every ``>= 400``, and for the
    interaction-history endpoints Graph's error body can echo the payload. The
    label has to be enough to tell "no such group" from "not allowed to read
    groups", because a collector branches on exactly that.
    """
    from worker.graph import GraphError

    body = json.dumps(
        {"error": {"code": "Authorization_RequestDenied", "message": CANARY}}
    )
    exc = GraphError(
        f"Graph 403: {body}", status_code=403, code="Authorization_RequestDenied"
    )
    # The message still carries the body here only because this test built it
    # that way; what matters is that the label does not.
    assert safe_error(exc) == "GraphError http_403 Authorization_RequestDenied"
    assert CANARY not in safe_error(exc)


def test_a_rate_limit_from_the_model_is_recognisable_without_its_text():
    """The analysis engine has to tell this one from a bad brief.

    A rate limit leaves the task in the backlog; a failure writes "this brief
    could not be analysed" against a conversation. The label keeps the class
    name, which is what makes the two distinguishable in the stored statistics
    after the text is gone.
    """
    from shared.llm import RateLimited

    label = safe_error(RateLimited(f"rate limited while judging: {CANARY}"))
    assert label == "RateLimited"
    assert CANARY not in label


@pytest.mark.parametrize("wording", ["Yes", "FICTIONAL_REPLY_CANARY", "UnknownFutureToken"])
def test_one_word_reply_cannot_survive_as_an_uncatalogued_error_code(wording):
    assert machine_code(wording) is None
    assert wording not in safe_error(_Refused("ignored", status_code=400, code=wording))
